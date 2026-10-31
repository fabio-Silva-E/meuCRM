"""
Atualiza a base CNPJ do CRM: baixa da Receita Federal para dados_rfb e aplica
no produtores.db, atualizando os cadastros e preservando telefone/e-mail já
preenchidos.

    AtualizadorRFB.exe                       # janela com botão
    AtualizadorRFB.exe --auto                # sem janela, mês mais recente
    AtualizadorRFB.exe --auto --mes 2026-10 --forcar
    AtualizadorRFB.exe --verificar           # caminhos, espaço e estado
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import baixarTodosOsArquivos as rfb
import config
import importar

ARQUIVO_LOG = config.PASTA_PROJETO / "atualizacao.log"


def registrar(mensagem: str) -> None:
    """O .exe não tem console: além do print, grava em atualizacao.log."""
    if sys.stdout is not None:
        try:
            print(mensagem, flush=True)
        except OSError:
            pass
    try:
        with ARQUIVO_LOG.open("a", encoding="utf-8") as arquivo:
            arquivo.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {mensagem}\n")
    except OSError:
        pass


def _tamanho_gb(caminho: Path) -> str:
    try:
        return f"{caminho.stat().st_size / 1024**3:.2f} GB"
    except OSError:
        return "indisponível"


def _ja_importado(mes: str) -> bool:
    """
    O mês já foi aplicado neste banco? O estado fica na pasta de CSVs, então
    confere o caminho do banco gravado por `marcar_importado` para não pular
    uma importação necessária depois de restaurar um banco antigo.
    """
    estado = rfb.carregar_estado()
    if not estado or estado.get("mes") != mes or not estado.get("importado"):
        return False
    banco_estado = estado.get("banco")
    if not banco_estado:
        return True
    return Path(banco_estado).resolve() == config.DB_FILE.resolve()


def _resumo_pulado() -> dict:
    return {
        "banco": str(config.DB_FILE),
        "arquivos": 0,
        "linhas": 0,
        "alteradas": 0,
        "segundos": 0.0,
        "novo": False,
        "pulado": True,
    }


def _registrar_fim(log, inicio: float, segundos_download: float, resumo: dict) -> None:
    total = time.time() - inicio
    log(
        f"FIM={time.strftime('%Y-%m-%d %H:%M:%S')} segundos={total:.0f} "
        f"download={segundos_download / 60:.1f} min "
        f"importacao={resumo['segundos'] / 60:.1f} min "
        f"banco_depois={_tamanho_gb(config.DB_FILE)}"
    )


def atualizar_base(
    mes: str | None = None,
    forcar: bool = False,
    log=print,
    progresso_download=None,
    progresso_importacao=None,
) -> tuple[str, dict]:
    inicio = time.time()
    log(
        f"INICIO={time.strftime('%Y-%m-%d %H:%M:%S')} "
        f"banco_antes={_tamanho_gb(config.DB_FILE)}"
    )

    # O mês já pode estar aplicado mesmo sem os CSVs no disco (eles são
    # apagados para liberar espaço). Nesse caso não há o que baixar.
    mes_alvo = mes
    if not forcar:
        if not mes_alvo:
            try:
                mes_alvo = rfb.mes_mais_recente()
            except rfb.ErroDownload as exc:
                log(f"Receita Federal inacessível ({exc}); seguindo o fluxo normal.")
                mes_alvo = None
        if mes_alvo and _ja_importado(mes_alvo):
            log(
                f"Base {mes_alvo} já está aplicada em {config.DB_FILE}; nada a fazer. "
                "Use --forcar para baixar e importar de novo."
            )
            resumo = _resumo_pulado()
            _registrar_fim(log, inicio, 0.0, resumo)
            return mes_alvo, resumo

    mes = rfb.baixar_e_converter(
        mes=mes_alvo or mes,
        forcar=forcar,
        log=log,
        progresso=progresso_download,
    )
    segundos_download = time.time() - inicio
    log(f"Download e conversão: {segundos_download / 60:.1f} min.")

    if not forcar and _ja_importado(mes):
        log(
            f"Base {mes} já está aplicada neste banco; importação pulada. "
            "Use --forcar para importar de novo."
        )
        resumo = _resumo_pulado()
    else:
        resumo = importar.importar(
            log=log,
            progresso=progresso_importacao,
        )
        rfb.marcar_importado(mes)
        log(f"Base {mes} aplicada ao banco.")

    _registrar_fim(log, inicio, segundos_download, resumo)
    return mes, resumo


# ----------------------------------------------------------------------
# Verificação
# ----------------------------------------------------------------------
def _tabelas_do_banco(banco: Path) -> list[str]:
    conexao = sqlite3.connect(f"file:{banco.as_posix()}?mode=ro", uri=True)
    try:
        return [
            linha[0]
            for linha in conexao.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
    finally:
        conexao.close()


def verificar(log=registrar) -> int:
    log(f"Programa: {config.PASTA_PROJETO}")
    banco = config.DB_FILE
    if banco.exists():
        log(f"Banco: {banco} ({banco.stat().st_size / 1024**3:.2f} GB)")
        try:
            tabelas = _tabelas_do_banco(banco)
        except sqlite3.Error as exc:
            log(f"  ATENÇÃO: banco ilegível ({exc}).")
        else:
            base = {"municipios", "cnaes", "estabelecimentos"}
            log(f"  Tabelas da base: {'OK' if base <= set(tabelas) else 'INCOMPLETAS'}")
    else:
        log(f"Banco: {banco} — NÃO EXISTE (será criado do zero)")

    log(f"CSVs:  {config.CSV_DIR}")
    if config.CSV_DIR.exists():
        arquivos = sorted(config.CSV_DIR.glob("*.csv"))
        if arquivos:
            for arquivo in arquivos:
                log(f"  {arquivo.name}: {arquivo.stat().st_size / 1024**2:,.0f} MB")
        else:
            log("  (nenhum CSV)")
    else:
        log("  (pasta ainda não existe)")

    estado = rfb.carregar_estado()
    log(f"Estado: {json.dumps(estado, ensure_ascii=False) if estado else '(vazio)'}")

    livre = shutil.disk_usage(config.PASTA_PROJETO).free / 1024**3
    log(f"Espaço livre: {livre:.1f} GB")

    try:
        mes = rfb.mes_mais_recente()
        arquivos_rede = rfb.arquivos_do_mes(mes)
    except rfb.ErroDownload as exc:
        log(f"Receita Federal: inacessível ({exc})")
        return 1
    total = sum(tamanho for _, tamanho in arquivos_rede)
    log(f"Receita Federal: base {mes} com {len(arquivos_rede)} arquivos ({total / 1024**3:.1f} GB)")
    log(f"  Downloads: {config.DOWNLOAD_DIR}")
    necessario = rfb.espaco_necessario(
        [
            (nome, tamanho)
            for nome, tamanho in arquivos_rede
            if not rfb.csv_do_zip(config.DOWNLOAD_DIR / nome).exists()
        ]
    )
    log(f"  Espaço necessário: ~{necessario / 1024**3:.1f} GB livres")
    if livre < necessario / 1024**3:
        log("  ATENÇÃO: espaço insuficiente para a próxima atualização.")
    return 0


# ----------------------------------------------------------------------
# Execução sem janela
# ----------------------------------------------------------------------
def executar_auto(mes: str | None, forcar: bool) -> int:
    ultimos: dict[str, int] = {}
    registrar(f"Início da atualização (mês: {mes or 'mais recente'}).")

    def progresso_download(nome: str, baixado: int, total: int) -> None:
        if not total:
            return
        percentual = int(baixado * 100 / total)
        if percentual >= ultimos.get(nome, -1) + 5:
            ultimos[nome] = percentual
            registrar(f"  {nome}: {percentual}%")

    def progresso_importacao(indice: int, total: int, arquivo: str, linhas: int) -> None:
        registrar(f"  [{indice}/{total}] {arquivo}: {linhas:,} linhas")

    try:
        mes_aplicado, resumo = atualizar_base(
            mes=mes,
            forcar=forcar,
            log=registrar,
            progresso_download=progresso_download,
            progresso_importacao=progresso_importacao,
        )
    except (rfb.ErroDownload, importar.ErroImportacao, OSError) as exc:
        registrar(f"ERRO: {exc}")
        return 1
    if resumo.get("pulado"):
        registrar(f"Concluído: base {mes_aplicado} já estava aplicada em {resumo['banco']}.")
    else:
        registrar(f"Concluído: base {mes_aplicado} aplicada em {resumo['banco']}.")
    return 0


# ----------------------------------------------------------------------
# Janela
# ----------------------------------------------------------------------
def abrir_janela(mes: str | None = None, forcar: bool = False) -> int:
    from PyQt5.QtCore import QThread, Qt, pyqtSignal
    from PyQt5.QtWidgets import (
        QApplication,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    class Worker(QThread):
        log = pyqtSignal(str)
        download = pyqtSignal(str, int)
        importacao = pyqtSignal(int, int, str, int)
        concluido = pyqtSignal(str, dict)
        falhou = pyqtSignal(str)

        def __init__(self, mes, forcar):
            super().__init__()
            self.mes = mes
            self.forcar = forcar
            self._ultimo: dict[str, int] = {}

        def _baixado(self, nome: str, baixado: int, total: int) -> None:
            if not total:
                return
            percentual = int(baixado * 100 / total)
            if percentual >= self._ultimo.get(nome, -1) + 1:
                self._ultimo[nome] = percentual
                self.download.emit(nome, percentual)

        def run(self) -> None:
            try:
                mes, resumo = atualizar_base(
                    mes=self.mes,
                    forcar=self.forcar,
                    log=self.log.emit,
                    progresso_download=self._baixado,
                    progresso_importacao=self.importacao.emit,
                )
            except Exception as exc:  # falha no worker precisa chegar à tela
                self.falhou.emit(f"{exc}")
                return
            self.concluido.emit(mes, resumo)

    class Janela(QWidget):
        def __init__(self):
            super().__init__()
            self.worker = None
            self.setWindowTitle("Atualizador da base CNPJ")
            self.resize(880, 560)

            layout = QVBoxLayout(self)
            caminhos = QLabel(
                f"Banco: {config.DB_FILE}\n"
                f"CSVs: {config.CSV_DIR}    Downloads: {config.DOWNLOAD_DIR}"
            )
            caminhos.setWordWrap(True)
            layout.addWidget(caminhos)

            self.mes = QLineEdit()
            self.mes.setPlaceholderText("AAAA-MM (vazio = mês mais recente da Receita)")
            self.mes.setText(mes or "")
            layout.addWidget(self.mes)

            self.btn = QPushButton("Atualizar base")
            self.btn.clicked.connect(self.iniciar)
            layout.addWidget(self.btn)

            self.download_label = QLabel("Download: aguardando")
            self.barra_download = QProgressBar()
            self.barra_download.setRange(0, 100)
            layout.addWidget(self.download_label)
            layout.addWidget(self.barra_download)

            self.importacao_label = QLabel("Importação: aguardando")
            self.barra_importacao = QProgressBar()
            layout.addWidget(self.importacao_label)
            layout.addWidget(self.barra_importacao)

            self.saida = QPlainTextEdit()
            self.saida.setReadOnly(True)
            layout.addWidget(self.saida, 1)

        def registrar(self, mensagem: str) -> None:
            self.saida.appendPlainText(mensagem)

        def iniciar(self) -> None:
            if self.worker and self.worker.isRunning():
                return
            if not config.DB_FILE.exists():
                resposta = QMessageBox.question(
                    self,
                    "Banco não encontrado",
                    f"{config.DB_FILE} não existe.\n\nCriar um banco novo "
                    "a partir dos arquivos da Receita? Isso pode demorar.",
                )
                if resposta != QMessageBox.Yes:
                    return

            self.btn.setEnabled(False)
            self.barra_download.setValue(0)
            self.barra_importacao.setRange(0, 0)
            self.saida.clear()
            self.registrar(f"Espaço livre: {shutil.disk_usage(config.PASTA_PROJETO).free / 1024**3:.1f} GB")

            self.worker = Worker(self.mes.text().strip() or None, forcar)
            self.worker.log.connect(self.registrar)
            self.worker.download.connect(self.ao_baixar)
            self.worker.importacao.connect(self.ao_importar)
            self.worker.concluido.connect(self.ao_concluir)
            self.worker.falhou.connect(self.ao_falhar)
            self.worker.start()

        def ao_baixar(self, nome: str, percentual: int) -> None:
            self.download_label.setText(f"Download: {nome} — {percentual}%")
            self.barra_download.setValue(percentual)

        def ao_importar(self, indice: int, total: int, arquivo: str, linhas: int) -> None:
            self.barra_importacao.setRange(0, total)
            self.barra_importacao.setValue(indice)
            self.importacao_label.setText(
                f"Importação: [{indice}/{total}] {arquivo} — {linhas:,} linhas"
            )

        def ao_concluir(self, mes: str, resumo: dict) -> None:
            self.barra_download.setValue(100)
            self.barra_importacao.setRange(0, 1)
            self.barra_importacao.setValue(1)
            if resumo.get("pulado"):
                self.registrar(f"Concluído: base {mes} já estava aplicada.")
                self.importacao_label.setText("Importação: já aplicada (pulada)")
            else:
                self.registrar(f"Concluído: base {mes} aplicada.")
                self.importacao_label.setText(
                    f"Importação: {resumo['linhas']:,} lidas, "
                    f"{resumo['alteradas']:,} alteradas"
                )
            self.btn.setEnabled(True)

        def ao_falhar(self, mensagem: str) -> None:
            self.registrar(f"ERRO: {mensagem}")
            self.btn.setEnabled(True)
            QMessageBox.critical(self, "Falha na atualização", mensagem)

    app = QApplication(sys.argv)
    app.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    janela = Janela()
    janela.show()
    return app.exec_()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Baixa a base CNPJ da Receita e atualiza o banco do CRM."
    )
    parser.add_argument("--auto", action="store_true", help="executa sem abrir janela")
    parser.add_argument("--verificar", action="store_true", help="mostra caminhos e estado")
    parser.add_argument("--mes", help="AAAA-MM (padrão: o mais recente)")
    parser.add_argument(
        "--forcar", action="store_true", help="baixa de novo mesmo se já estiver pronta"
    )
    args = parser.parse_args(argv)

    if args.verificar:
        return verificar()

    if args.auto:
        try:
            return executar_auto(args.mes, args.forcar)
        except Exception as exc:  # erro inesperado no modo sem janela
            registrar(traceback.format_exc())
            registrar(f"ERRO: {exc}")
            return 1

    try:
        return abrir_janela(args.mes, args.forcar)
    except ImportError as exc:
        registrar(f"PyQt5 indisponível ({exc}). Use --auto ou --verificar.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
