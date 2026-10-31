r"""
Atualiza produtores.db a partir dos CSVs que baixarTodosOsArquivos.py deixou
em dados_rfb.

- CNPJ novo: é inserido.
- CNPJ existente: CNAE, endereço, complemento, bairro, CEP, UF e município
  são atualizados; telefone e e-mail só são preenchidos quando estão vazios,
  preservando os contatos já trabalhados no CRM.

    python atualizador_banco\importar.py
    python atualizador_banco\importar.py --db C:\copia\produtores.db --somente-novos
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config

LOTE = 200_000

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
CABECALHO_SIMPLES = ["id", "nome"]

SQL_CRIAR_TABELAS = (
    """
    CREATE TABLE IF NOT EXISTS municipios(
        id INTEGER PRIMARY KEY,
        nome TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cnaes(
        id INTEGER PRIMARY KEY,
        nome TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS estabelecimentos(
        cnpj TEXT PRIMARY KEY,
        cnae INTEGER,
        endereco TEXT,
        complemento TEXT,
        bairro TEXT,
        cep TEXT,
        uf TEXT,
        id_cidade INTEGER,
        telefone TEXT,
        email TEXT
    )
    """,
)

INDICES = {
    "idx_cnae": "estabelecimentos(cnae)",
    "idx_cidade": "estabelecimentos(id_cidade)",
    "idx_uf": "estabelecimentos(uf)",
    "idx_bairro": "estabelecimentos(bairro)",
    "idx_telefone": "estabelecimentos(telefone)",
    "idx_email": "estabelecimentos(email)",
}

SQL_SIMPLES = """
    INSERT INTO {tabela} (id, nome) VALUES (?, ?)
    ON CONFLICT(id) DO UPDATE SET nome = excluded.nome
    WHERE {tabela}.nome IS NOT excluded.nome
"""

SQL_ESTABELECIMENTO = """
    INSERT INTO estabelecimentos
        (cnpj, cnae, endereco, complemento, bairro, cep, uf, id_cidade, telefone, email)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(cnpj) DO UPDATE SET
        cnae = excluded.cnae,
        endereco = excluded.endereco,
        complemento = excluded.complemento,
        bairro = excluded.bairro,
        cep = excluded.cep,
        uf = excluded.uf,
        id_cidade = excluded.id_cidade,
        telefone = CASE
            WHEN estabelecimentos.telefone IS NULL OR TRIM(estabelecimentos.telefone) = ''
            THEN excluded.telefone
            ELSE estabelecimentos.telefone
        END,
        email = CASE
            WHEN estabelecimentos.email IS NULL OR TRIM(estabelecimentos.email) = ''
            THEN excluded.email
            ELSE estabelecimentos.email
        END
    WHERE
        estabelecimentos.cnae IS NOT excluded.cnae
        OR estabelecimentos.endereco IS NOT excluded.endereco
        OR estabelecimentos.complemento IS NOT excluded.complemento
        OR estabelecimentos.bairro IS NOT excluded.bairro
        OR estabelecimentos.cep IS NOT excluded.cep
        OR estabelecimentos.uf IS NOT excluded.uf
        OR estabelecimentos.id_cidade IS NOT excluded.id_cidade
        OR (
            (estabelecimentos.telefone IS NULL OR TRIM(estabelecimentos.telefone) = '')
            AND excluded.telefone IS NOT NULL AND TRIM(excluded.telefone) <> ''
        )
        OR (
            (estabelecimentos.email IS NULL OR TRIM(estabelecimentos.email) = '')
            AND excluded.email IS NOT NULL AND TRIM(excluded.email) <> ''
        )
"""

SQL_ESTABELECIMENTO_SO_NOVOS = """
    INSERT INTO estabelecimentos
        (cnpj, cnae, endereco, complemento, bairro, cep, uf, id_cidade, telefone, email)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(cnpj) DO NOTHING
"""


class ErroImportacao(Exception):
    """Falha que impede a importação."""


def _conectar(caminho: Path) -> sqlite3.Connection:
    conexao = sqlite3.connect(caminho, timeout=60)
    conexao.execute("PRAGMA busy_timeout=60000")
    conexao.execute("PRAGMA synchronous=NORMAL")
    conexao.execute("PRAGMA temp_store=MEMORY")
    conexao.execute("PRAGMA cache_size=-1000000")
    try:
        conexao.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    return conexao


def criar_tabelas(conexao: sqlite3.Connection, log) -> None:
    for sql in SQL_CRIAR_TABELAS:
        conexao.execute(sql)
    faltando = [
        (nome, coluna)
        for nome, coluna in INDICES.items()
        if not conexao.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (nome,)
        ).fetchone()
    ]
    if faltando:
        log(f"Criando {len(faltando)} índice(s)…")
        for nome, coluna in faltando:
            conexao.execute(f"CREATE INDEX IF NOT EXISTS {nome} ON {coluna}")
    conexao.commit()


def _conferir_cabecalho(arquivo: Path, cabecalho: list[str] | None, esperado: list[str]) -> None:
    if cabecalho != esperado:
        raise ErroImportacao(
            f"{arquivo.name} está em formato antigo ou desconhecido "
            f"(cabeçalho: {cabecalho}). Baixe os dados de novo com "
            "baixarTodosOsArquivos.py."
        )


def _inteiro(valor: str) -> int | None:
    try:
        return int(valor)
    except ValueError:
        return None


def _valores_estabelecimento(linha: list[str]) -> tuple | None:
    cnpj = linha[0].strip()
    if not cnpj:
        return None
    return (
        cnpj,
        _inteiro(linha[1].strip()),
        linha[2].strip(),
        linha[3].strip(),
        linha[4].strip(),
        linha[5].strip(),
        linha[6].strip(),
        _inteiro(linha[7].strip()),
        linha[8].strip(),
        linha[9].strip().lower(),
    )


def _importar_simples(conexao, arquivo: Path, tabela: str, log) -> int:
    sql = SQL_SIMPLES.format(tabela=tabela)
    total = 0
    with arquivo.open("r", encoding="utf-8-sig", newline="") as arq:
        leitor = csv.reader(arq, delimiter=";")
        _conferir_cabecalho(arquivo, next(leitor, None), CABECALHO_SIMPLES)
        lote = []
        for linha in leitor:
            if len(linha) < 2 or not linha[0].strip():
                continue
            identificador = _inteiro(linha[0].strip())
            if identificador is None:
                continue
            lote.append((identificador, linha[1].strip()))
            if len(lote) >= LOTE:
                conexao.executemany(sql, lote)
                conexao.commit()
                total += len(lote)
                lote.clear()
    if lote:
        conexao.executemany(sql, lote)
        conexao.commit()
        total += len(lote)
    log(f"{tabela}: {total:,} registros lidos.")
    return total


def _importar_estabelecimentos(
    conexao,
    arquivo: Path,
    sql: str,
    log,
    indice: int,
    total_arquivos: int,
    progresso=None,
) -> tuple[int, int]:
    inicio = time.time()
    lidos = 0
    with arquivo.open("r", encoding="utf-8-sig", newline="") as arq:
        leitor = csv.reader(arq, delimiter=";")
        _conferir_cabecalho(arquivo, next(leitor, None), CABECALHO_ESTABELECIMENTOS)
        lote = []
        for linha in leitor:
            if len(linha) < len(CABECALHO_ESTABELECIMENTOS):
                continue
            valores = _valores_estabelecimento(linha)
            if valores is None:
                continue
            lote.append(valores)
            if len(lote) >= LOTE:
                conexao.executemany(sql, lote)
                conexao.commit()
                lidos += len(lote)
                lote.clear()
                if progresso:
                    progresso(indice, total_arquivos, arquivo.name, lidos)
        if lote:
            conexao.executemany(sql, lote)
            conexao.commit()
            lidos += len(lote)

    if progresso:
        progresso(indice, total_arquivos, arquivo.name, lidos)
    log(
        f"{arquivo.name}: {lidos:,} registros em "
        f"{time.time() - inicio:.0f}s."
    )
    return lidos, int(time.time() - inicio)


def importar(
    db: Path | str | None = None,
    csv_dir: Path | str | None = None,
    somente_novos: bool = False,
    log=print,
    progresso=None,
) -> dict:
    """
    Aplica os CSVs no banco. `progresso(indice, total_arquivos, arquivo, linhas)`
    é chamado a cada lote importado.
    """
    banco = Path(db) if db else config.DB_FILE
    pasta = Path(csv_dir) if csv_dir else config.CSV_DIR

    arquivos = sorted(pasta.glob("Estabelecimentos*.csv"))
    obrigatorios = [pasta / "Municipios.csv", pasta / "Cnaes.csv"]
    faltando = [arq.name for arq in obrigatorios + arquivos if not arq.exists()]
    if faltando:
        raise ErroImportacao(
            f"Faltam arquivos em {pasta}: {', '.join(faltando)}. "
            "Rode baixarTodosOsArquivos.py antes de importar."
        )
    if not arquivos:
        raise ErroImportacao(
            f"Nenhum Estabelecimentos*.csv encontrado em {pasta}. "
            "Rode baixarTodosOsArquivos.py antes de importar."
        )

    novo = not banco.exists()
    banco.parent.mkdir(parents=True, exist_ok=True)

    log(("Criando " if novo else "Atualizando ") + str(banco) + "…")
    conexao = _conectar(banco)
    try:
        criar_tabelas(conexao, log)
        _importar_simples(conexao, pasta / "Municipios.csv", "municipios", log)
        _importar_simples(conexao, pasta / "Cnaes.csv", "cnaes", log)

        sql = SQL_ESTABELECIMENTO_SO_NOVOS if somente_novos else SQL_ESTABELECIMENTO
        if somente_novos:
            log("Modo somente novos: CNPJs já existentes não serão tocados.")

        linhas = 0
        alteradas = 0
        segundos = 0
        for indice, arquivo in enumerate(arquivos, start=1):
            antes = conexao.total_changes
            lidos, gasto = _importar_estabelecimentos(
                conexao, arquivo, sql, log, indice, len(arquivos), progresso
            )
            linhas += lidos
            segundos += gasto
            alteradas += conexao.total_changes - antes

        conexao.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conexao.execute("PRAGMA optimize")
        conexao.commit()
    except sqlite3.OperationalError as exc:
        raise ErroImportacao(
            f"O banco não pôde ser gravado ({exc}). Feche o CRM e tente de novo."
        ) from exc
    finally:
        conexao.close()

    resumo = {
        "banco": str(banco),
        "arquivos": len(arquivos),
        "linhas": linhas,
        "alteradas": alteradas,
        "segundos": segundos,
        "novo": novo,
    }
    log(
        f"Pronto: {linhas:,} registros lidos, {alteradas:,} inseridos/atualizados "
        f"em {segundos / 60:.1f} min."
    )
    return resumo


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Importa os CSVs da Receita no banco do CRM, atualizando o que já existe."
    )
    parser.add_argument("--db", help="caminho do produtores.db (padrão: core/database)")
    parser.add_argument("--csv-dir", help="pasta dos CSVs (padrão: dados_rfb)")
    parser.add_argument(
        "--somente-novos",
        action="store_true",
        help="insere apenas CNPJs que ainda não estão no banco",
    )
    args = parser.parse_args(argv)

    try:
        importar(
            db=args.db,
            csv_dir=args.csv_dir,
            somente_novos=args.somente_novos,
            log=lambda mensagem: print(mensagem, flush=True),
        )
    except (ErroImportacao, OSError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
