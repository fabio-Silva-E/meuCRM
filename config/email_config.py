"""Configuração SMTP preenchida pela tela E-mail, salva fora do banco.

No aplicativo desktop o arquivo fica em %APPDATA%\\FabioConnectCRM\\email.json.
Os valores do arquivo têm prioridade sobre o .env; este último continua valendo
quando a tela ainda não foi usada.
"""
import json
import os
import re
from pathlib import Path

SEGURANCAS = ("tls", "ssl", "nenhuma")
_HOST = re.compile(r"^[A-Za-z0-9.-]+$")


def caminho():
    escolhido = os.environ.get("FABIOCONNECT_EMAIL_CONFIG", "").strip()
    if escolhido:
        return Path(escolhido)
    base = Path(os.environ.get("APPDATA", Path.home())) / "FabioConnectCRM"
    return base / "email.json"


def carregar():
    try:
        dados = json.loads(caminho().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(dados, dict):
        return {}
    return _normalizar(dados)


def validar(host, porta, seguranca, usuario, senha, remetente, senha_atual=""):
    """Devolve (configuração, erro). A senha em branco mantém a atual."""
    host = str(host or "").strip()
    usuario = str(usuario or "").strip()
    remetente = str(remetente or "").strip()
    seguranca = str(seguranca or "").strip().lower()
    senha = str(senha or "") or str(senha_atual or "")

    if not host:
        return None, "Informe o servidor SMTP."
    if not _HOST.match(host):
        return None, "O servidor deve ter apenas letras, números, pontos e hífens."
    try:
        porta = int(str(porta or "").strip())
    except (TypeError, ValueError):
        return None, "Informe uma porta válida."
    if not 1 <= porta <= 65535:
        return None, "A porta deve estar entre 1 e 65535."
    if seguranca not in SEGURANCAS:
        return None, "Escolha a segurança da conexão."
    if not usuario:
        return None, "Informe o usuário do servidor (normalmente o e-mail)."
    if not senha:
        return None, "Informe a senha de app do e-mail."
    if remetente and ("\n" in remetente or "\r" in remetente):
        return None, "O remetente não pode ter quebras de linha."
    if len(remetente) > 200:
        return None, "O remetente deve ter até 200 caracteres."

    return {
        "host": host,
        "porta": porta,
        "seguranca": seguranca,
        "usuario": usuario,
        "senha": senha,
        "remetente": remetente,
    }, ""


def salvar(config):
    destino = caminho()
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_name(destino.name + ".tmp")
    temporario.write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporario, destino)


def _normalizar(dados):
    seguranca = str(dados.get("seguranca") or "").strip().lower()
    if seguranca not in SEGURANCAS:
        seguranca = "tls"
    try:
        porta = int(dados.get("porta"))
    except (TypeError, ValueError):
        porta = 465 if seguranca == "ssl" else 587
    if not 1 <= porta <= 65535:
        porta = 465 if seguranca == "ssl" else 587
    return {
        "host": str(dados.get("host") or "").strip(),
        "porta": porta,
        "seguranca": seguranca,
        "usuario": str(dados.get("usuario") or "").strip(),
        "senha": str(dados.get("senha") or ""),
        "remetente": str(dados.get("remetente") or "").strip(),
    }
