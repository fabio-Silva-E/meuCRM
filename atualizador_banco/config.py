"""
Caminhos usados pelas ferramentas de atualização do banco.

Funciona tanto rodando pelo código-fonte quanto pelo executável: no .exe,
`__file__` aponta para a pasta temporária do PyInstaller, então a raiz do
projeto é a pasta onde o executável está.
"""
import os
import sys
from pathlib import Path

PASTA_ATUALIZADOR = Path(__file__).resolve().parent


def _raiz_projeto() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return PASTA_ATUALIZADOR.parent


PASTA_PROJETO = _raiz_projeto()


def _banco_padrao() -> Path:
    """Aceita o .exe tanto ao lado do banco quanto ao lado da pasta do CRM."""
    if getattr(sys, "frozen", False):
        pasta_crm = PASTA_PROJETO / "FabioConnectCRM"
        candidatos = (
            PASTA_PROJETO / "core" / "database" / "produtores.db",
            pasta_crm / "core" / "database" / "produtores.db",
        )
        for candidato in candidatos:
            if candidato.exists():
                return candidato
        # Banco ainda não existe: com a pasta do CRM ao lado, cria o banco
        # dentro dela, onde o app procura.
        return candidatos[1] if pasta_crm.is_dir() else candidatos[0]
    return PASTA_PROJETO / "core" / "database" / "produtores.db"


DB_FILE = Path(os.environ.get("FABIOCONNECT_DB_PATH") or _banco_padrao())

CSV_DIR = Path(
    os.environ.get("ATUALIZADOR_CSV_DIR") or PASTA_PROJETO / "dados_rfb"
)

DOWNLOAD_DIR = Path(
    os.environ.get("ATUALIZADOR_DOWNLOAD_DIR") or PASTA_PROJETO / "downloads"
)

ARQUIVO_ESTADO = CSV_DIR / "_estado.json"
