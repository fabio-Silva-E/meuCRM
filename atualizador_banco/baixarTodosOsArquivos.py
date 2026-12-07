r"""
Baixa os arquivos abertos da Receita Federal (CNPJ) e converte para CSV.

Usa o WebDAV público do share, sem navegador. Baixa apenas o necessário:
Cnaes.zip, Municipios.zip e Estabelecimentos0..9.zip.

    python atualizador_banco\baixarTodosOsArquivos.py            # mês mais recente
    python atualizador_banco\baixarTodosOsArquivos.py --mes 2026-10 --forcar
"""
from __future__ import annotations

import argparse
import base64
import csv
import http.client
import io
import json
import os
import re
import shutil
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from zipfile import BadZipFile, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config

SHARE_ID = "gn672Ad4CF8N6TK"
WEBDAV_URL = "https://arquivos.receitafederal.gov.br/public.php/webdav"
PASTA_CNPJ = "/Dados/Cadastros/CNPJ"
ARQUIVOS_FIXOS = ("Municipios.zip", "Cnaes.zip")
PADRAO_ESTABELECIMENTOS = re.compile(r"Estabelecimentos(\d+)\.zip$")
PADRAO_MES = re.compile(r"^\d{4}-\d{2}$")
CABECALHO_ESTABELECIMENTOS = [
    "cnpj",
    "cnae",
    "endereco",
    "complemento",
    "bairro",
    "cep",
    "uf",
    "id_cidade",
    "telefone",
    "email",
]
BLOCO_DOWNLOAD = 1024 * 256
# A Receita limita ~0,5 MB/s por conexão; 4 conexões ~= 2 MB/s e mantêm no
# máximo 4 ZIPs no disco (cada um é apagado logo após a conversão).
CONEXOES_PADRAO = 4


class ErroDownload(Exception):
    """Falha ao falar com o share da Receita Federal."""


# ----------------------------------------------------------------------
# WebDAV
# ----------------------------------------------------------------------
def _autorizacao() -> str:
    token = base64.b64encode(f"{SHARE_ID}:".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


# Em algumas máquinas o Windows não tem a cadeia de CAs que a Receita exige
# ("unable to get local issuer certificate"). O pacote certifi carrega o
# conjunto Mozilla e funciona igual no EXE (PyInstaller empacota o cacert.pem).
_contexto = None


def _contexto_ssl() -> ssl.SSLContext:
    global _contexto
    if _contexto is None:
        try:
            import certifi

            _contexto = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            _contexto = ssl.create_default_context()
    return _contexto


def _abrir(caminho: str, metodo: str = "GET", cabecalhos: dict | None = None):
    url = WEBDAV_URL + urllib.parse.quote(caminho, safe="/")
    requisicao = urllib.request.Request(url, method=metodo)
    requisicao.add_header("Authorization", _autorizacao())
    for chave, valor in (cabecalhos or {}).items():
        requisicao.add_header(chave, valor)
    try:
        return urllib.request.urlopen(requisicao, timeout=60, context=_contexto_ssl())
    except urllib.error.HTTPError as exc:
        raise ErroDownload(
            f"O share da Receita respondeu HTTP {exc.code} para {caminho}."
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ErroDownload(f"Não foi possível acessar o share da Receita: {exc}") from exc


def listar_pasta(caminho: str) -> list[dict]:
    """Lista uma pasta do share: nome, se é pasta, tamanho e data."""
    resposta = _abrir(caminho, metodo="PROPFIND", cabecalhos={"Depth": "1"})
    with resposta:
        corpo = resposta.read()
    try:
        raiz = ET.fromstring(corpo)
    except ET.ParseError as exc:
        raise ErroDownload("Resposta inválida do share da Receita.") from exc

    ns = {"d": "DAV:"}
    itens = []
    for no in raiz.findall("d:response", ns):
        href = no.findtext("d:href", default="", namespaces=ns)
        nome = href.rstrip("/").rsplit("/", 1)[-1]
        if not nome:
            continue
        prop = no.find("d:propstat/d:prop", ns)
        if prop is None:
            continue
        tamanho = prop.findtext("d:getcontentlength", default="0", namespaces=ns)
        data = prop.findtext("d:getlastmodified", default="", namespaces=ns)
        colecao = prop.find("d:resourcetype/d:collection", ns) is not None
        itens.append(
            {"nome": nome, "pasta": colecao, "tamanho": int(tamanho or 0), "data": data}
        )
    return itens


def listar_meses() -> list[str]:
    itens = listar_pasta(PASTA_CNPJ)
    meses = sorted(
        item["nome"]
        for item in itens
        if item["pasta"] and PADRAO_MES.match(item["nome"])
    )
    if not meses:
        raise ErroDownload("Nenhuma pasta mensal encontrada no share da Receita.")
    return meses


def mes_mais_recente() -> str:
    return listar_meses()[-1]


def arquivos_do_mes(mes: str) -> list[tuple[str, int]]:
    itens = listar_pasta(f"{PASTA_CNPJ}/{mes}")
    encontrados = {item["nome"]: item["tamanho"] for item in itens if not item["pasta"]}
    esperados = list(ARQUIVOS_FIXOS) + [f"Estabelecimentos{i}.zip" for i in range(10)]
    faltando = [nome for nome in esperados if nome not in encontrados]
    if faltando:
        raise ErroDownload(
            f"A base {mes} está incompleta na Receita; faltam: {', '.join(faltando)}."
        )

    estabelecimentos = sorted(
        (nome for nome in encontrados if PADRAO_ESTABELECIMENTOS.match(nome)),
        key=lambda nome: int(PADRAO_ESTABELECIMENTOS.match(nome).group(1)),
    )
    return [(nome, encontrados[nome]) for nome in (*ARQUIVOS_FIXOS, *estabelecimentos)]


# ----------------------------------------------------------------------
# Estado (para retomar um download interrompido)
# ----------------------------------------------------------------------
def carregar_estado() -> dict:
    try:
        return json.loads(config.ARQUIVO_ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def salvar_estado(estado: dict) -> None:
    config.ARQUIVO_ESTADO.parent.mkdir(parents=True, exist_ok=True)
    temporario = config.ARQUIVO_ESTADO.with_name(config.ARQUIVO_ESTADO.name + ".tmp")
    temporario.write_text(
        json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporario, config.ARQUIVO_ESTADO)


def _estado_do_mes(estado: dict, mes: str) -> dict:
    if estado.get("mes") != mes:
        return {"mes": mes, "baixados": [], "convertidos": [], "importado": False}
    estado.setdefault("baixados", [])
    estado.setdefault("convertidos", [])
    estado.setdefault("importado", False)
    return estado


def marcar_importado(mes: str, banco: Path | str | None = None) -> None:
    """Guarda o mês e em qual banco ele foi aplicado (evita pular importação
    num banco restaurado, quando a pasta de CSVs é reaproveitada)."""
    estado = _estado_do_mes(carregar_estado(), mes)
    estado["importado"] = True
    estado["banco"] = str(Path(banco or config.DB_FILE).resolve())
    salvar_estado(estado)


def csv_do_zip(zip_path: Path) -> Path:
    return config.CSV_DIR / f"{zip_path.stem}.csv"


TAMANHO_CSV_ESTIMADO = 650 * 1024**2  # CSV de um Estabelecimentos (~520 MB medidos)


def espaco_necessario(pendentes: list[tuple[str, int]]) -> int:
    """
    Bytes ainda a baixar (descontando o .part) + o CSV temporário de cada
    Estabelecimentos + margem. Contar os 12 ZIPs inteiros de uma vez
    superestimava o pico, porque o ZIP é apagado após a conversão.
    """
    restante = csvs = 0
    for nome, tamanho in pendentes:
        parcial = config.DOWNLOAD_DIR / f"{nome}.part"
        baixado = parcial.stat().st_size if parcial.exists() else 0
        restante += max(0, tamanho - baixado)
        if nome.startswith("Estabelecimentos"):
            csvs += TAMANHO_CSV_ESTIMADO
    return restante + csvs + 1024**3


def conferir_espaco(pendentes: list[tuple[str, int]], log) -> None:
    necessario = espaco_necessario(pendentes)
    livre = shutil.disk_usage(config.PASTA_PROJETO).free
    log(
        f"Espaço livre em disco: {livre / 1024**3:.1f} GB "
        f"(necessário ~{necessario / 1024**3:.1f} GB)."
    )
    if livre < necessario:
        raise ErroDownload(
            "Espaço insuficiente para baixar e converter os arquivos. "
            f"Libere pelo menos {(necessario - livre) / 1024**3:.1f} GB e tente de novo."
        )


# ----------------------------------------------------------------------
# Download e conversão
# ----------------------------------------------------------------------
def _zip_valido(caminho: Path) -> bool:
    with caminho.open("rb") as arq:
        return arq.read(4) == b"PK\x03\x04"


def baixar_arquivo(mes: str, nome: str, tamanho: int, log, progresso=None) -> Path:
    config.DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    destino = config.DOWNLOAD_DIR / nome
    parcial = destino.with_name(destino.name + ".part")

    for tentativa in (1, 2, 3):
        inicio = parcial.stat().st_size if parcial.exists() else 0
        if tentativa > 1:
            log(f"Retomando {nome} em {inicio / 1024**2:,.0f} MB ({tentativa}/3).")

        try:
            cabecalhos = {"Range": f"bytes={inicio}-"} if inicio else {}
            resposta = _abrir(f"{PASTA_CNPJ}/{mes}/{nome}", cabecalhos=cabecalhos)
            with resposta:
                if inicio and resposta.status != 206:
                    inicio = 0
                restante = int(resposta.headers.get("Content-Length") or 0)
                total = inicio + restante if restante else tamanho
                modo = "ab" if inicio else "wb"
                baixado = inicio
                with parcial.open(modo) as arquivo:
                    while True:
                        bloco = resposta.read(BLOCO_DOWNLOAD)
                        if not bloco:
                            break
                        arquivo.write(bloco)
                        baixado += len(bloco)
                        if progresso:
                            progresso(nome, baixado, total)
        except (ErroDownload, OSError, http.client.HTTPException) as exc:
            # Queda de conexão ou socket parado (a Receita limita a velocidade
            # por conexão e às vezes não manda nada por mais de 60 s). O que já
            # veio está no .part, então a nova tentativa continua de onde parou.
            if tentativa == 3:
                raise ErroDownload(
                    f"Falha de rede ao baixar {nome} em 3 tentativas: {exc}"
                ) from exc
            log(f"{nome}: falha de rede ({exc}); tentando de novo.")
            time.sleep(3)
            continue

        if tamanho and parcial.stat().st_size != tamanho:
            if tentativa < 3:
                log(
                    f"{nome} caiu em {parcial.stat().st_size:,} de {tamanho:,} bytes; "
                    "retomando."
                )
                continue
            raise ErroDownload(
                f"Download de {nome} incompleto: {parcial.stat().st_size} de {tamanho} bytes."
            )

        # Um .part interrompido pode estar corrompido: retomar sobre ele geraria
        # um ZIP inválido. Nesse caso baixa do zero uma única vez.
        if inicio < (tamanho or 0) and not _zip_valido(parcial):
            parcial.unlink()
            if tentativa == 1:
                log(f"{nome} parcial ilegível; baixando de novo do início.")
                continue
            raise ErroDownload(f"Download de {nome} corrompido; tente de novo.")

        os.replace(parcial, destino)
        log(f"Download concluído: {nome} ({destino.stat().st_size / 1024**2:.0f} MB).")
        return destino

    raise ErroDownload(f"Download de {nome} não concluído.")


def _celulas_estabelecimento(linha: list[str]) -> list:
    cnpj = linha[0].zfill(8) + linha[1].zfill(4) + linha[2].zfill(2)
    endereco = " ".join(
        parte.strip() for parte in (linha[13], linha[14], linha[15])
    ).strip()
    telefone = linha[21].strip() + linha[22].strip()
    return [
        cnpj,
        linha[11],
        endereco,
        linha[16],
        linha[17],
        linha[18],
        linha[19],
        linha[20],
        telefone,
        linha[27],
    ]


def converter_zip(zip_path: Path, log) -> Path:
    """
    Converte o ZIP em CSV no formato usado pelo banco. O arquivo final só é
    substituído quando a conversão termina; se falhar, o CSV anterior fica.
    """
    config.CSV_DIR.mkdir(parents=True, exist_ok=True)
    destino = csv_do_zip(zip_path)
    temporario = destino.with_name(destino.name + ".tmp")
    estabelecimentos = zip_path.stem.startswith("Estabelecimentos")

    convertidas = ignoradas = 0
    try:
        with ZipFile(zip_path) as zip_aberto:
            with zip_aberto.open(zip_aberto.namelist()[0]) as origem, temporario.open(
                "w", newline="", encoding="utf-8"
            ) as saida:
                leitor = csv.reader(
                    io.TextIOWrapper(origem, encoding="latin1"), delimiter=";"
                )
                escritor = csv.writer(saida, delimiter=";")
                escritor.writerow(
                    CABECALHO_ESTABELECIMENTOS if estabelecimentos else ["id", "nome"]
                )
                for numero, linha in enumerate(leitor, start=1):
                    if estabelecimentos:
                        if numero == 1 and len(linha) < 28:
                            raise ErroDownload(
                                f"Layout inesperado em {zip_path.name}: a primeira "
                                "linha não tem as colunas esperadas da Receita."
                            )
                        if len(linha) < 28:
                            ignoradas += 1
                            continue
                        if not linha[0].strip():
                            ignoradas += 1
                            continue
                        escritor.writerow(_celulas_estabelecimento(linha))
                    else:
                        if len(linha) < 2:
                            ignoradas += 1
                            continue
                        escritor.writerow([linha[0], linha[1]])
                    convertidas += 1
    except BadZipFile as exc:
        temporario.unlink(missing_ok=True)
        zip_path.unlink(missing_ok=True)
        raise ErroDownload(
            f"O arquivo {zip_path.name} veio corrompido e foi apagado; "
            "rode o download de novo."
        ) from exc
    except Exception:
        temporario.unlink(missing_ok=True)
        raise

    os.replace(temporario, destino)
    zip_path.unlink(missing_ok=True)
    log(
        f"Convertido: {destino.name} ({convertidas:,} linhas"
        + (f", {ignoradas:,} ignoradas" if ignoradas else "")
        + ")."
    )
    return destino


def baixar_e_converter(
    mes: str | None = None,
    forcar: bool = False,
    log=print,
    progresso=None,
    conexoes: int = CONEXOES_PADRAO,
) -> str:
    """Garante os CSVs do mês no disco. Devolve o mês processado."""
    mes = mes or mes_mais_recente()
    log(f"Base selecionada: {mes}.")

    arquivos = arquivos_do_mes(mes)
    total_mb = sum(tamanho for _, tamanho in arquivos) / 1024**2
    log(f"Arquivos necessários: {len(arquivos)} ({total_mb:,.0f} MB).")

    estado = _estado_do_mes(carregar_estado(), mes)
    if estado["importado"] and not forcar:
        if all(csv_do_zip(config.DOWNLOAD_DIR / nome).exists() for nome, _ in arquivos):
            log(f"A base {mes} já está baixada e importada. Nada a fazer.")
            return mes

    conferir_espaco(
        [
            (nome, tamanho)
            for nome, tamanho in arquivos
            if forcar or not csv_do_zip(config.DOWNLOAD_DIR / nome).exists()
        ],
        log,
    )

    def converter(nome: str) -> None:
        converter_zip(config.DOWNLOAD_DIR / nome, log=log)
        if nome not in estado["convertidos"]:
            estado["convertidos"].append(nome)
        if nome in estado["baixados"]:
            estado["baixados"].remove(nome)
        salvar_estado(estado)

    faltam: list[tuple[str, int]] = []
    for nome, tamanho in arquivos:
        csv_saida = csv_do_zip(config.DOWNLOAD_DIR / nome)
        if not forcar and nome in estado["convertidos"] and csv_saida.exists():
            log(f"Já convertido nesta atualização: {csv_saida.name}.")
            continue

        zip_path = config.DOWNLOAD_DIR / nome
        if not forcar and zip_path.exists() and nome in estado["baixados"]:
            log(f"Convertendo o ZIP já baixado: {nome}.")
            converter(nome)
            continue

        faltam.append((nome, tamanho))

    if not faltam:
        salvar_estado(estado)
        return mes

    if conexoes <= 1:
        for nome, tamanho in faltam:
            log(f"Baixando {nome} ({tamanho / 1024**2:,.0f} MB)…")
            baixar_arquivo(mes, nome, tamanho, log=log, progresso=progresso)
            estado["baixados"].append(nome)
            salvar_estado(estado)
            converter(nome)
        salvar_estado(estado)
        return mes

    log(f"Baixando {len(faltam)} arquivo(s) com até {conexoes} conexões simultâneas.")
    executor = ThreadPoolExecutor(max_workers=conexoes)
    fila = list(faltam)
    ativos: dict = {}
    falhas: list[str] = []
    try:
        while fila or ativos:
            while fila and len(ativos) < conexoes:
                nome, tamanho = fila.pop(0)
                log(f"Baixando {nome} ({tamanho / 1024**2:,.0f} MB)…")
                ativos[
                    executor.submit(baixar_arquivo, mes, nome, tamanho, log, progresso)
                ] = nome

            concluidos, _ = wait(ativos, return_when=FIRST_COMPLETED)
            for futuro in concluidos:
                nome = ativos.pop(futuro)
                # Uma conexão que cai não deve derrubar os outros downloads:
                # o .part fica no disco e é retomado na próxima execução.
                try:
                    futuro.result()
                except ErroDownload as exc:
                    log(f"ERRO: {exc}")
                    falhas.append(nome)
                    continue
                estado["baixados"].append(nome)
                salvar_estado(estado)
                converter(nome)
    except BaseException:
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    executor.shutdown()
    salvar_estado(estado)
    if falhas:
        raise ErroDownload(
            "Não foi possível baixar: "
            + ", ".join(falhas)
            + ". Rode de novo para retomar de onde parou."
        )
    return mes


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Baixa e converte a base CNPJ da Receita Federal."
    )
    parser.add_argument("--mes", help="AAAA-MM (padrão: o mais recente disponível)")
    parser.add_argument(
        "--forcar", action="store_true", help="baixa de novo mesmo se já estiver pronta"
    )
    parser.add_argument(
        "--conexoes",
        type=int,
        default=CONEXOES_PADRAO,
        help=f"downloads simultâneos (padrão: {CONEXOES_PADRAO})",
    )
    args = parser.parse_args(argv)

    ultimos: dict[str, int] = {}

    def progresso(nome, baixado, total):
        if not total:
            return
        percentual = int(baixado * 100 / total)
        if percentual >= ultimos.get(nome, -1) + 2:
            ultimos[nome] = percentual
            print(f"  {nome}: {percentual}%", flush=True)

    try:
        mes = baixar_e_converter(
            args.mes,
            args.forcar,
            log=lambda mensagem: print(mensagem, flush=True),
            progresso=progresso,
            conexoes=max(1, args.conexoes),
        )
    except ErroDownload as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    print(f"Base {mes} pronta em {config.CSV_DIR}.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
