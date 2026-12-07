"""Envio de e-mails para os contatos selecionados na Busca."""
from email.message import MIMEPart
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMessage, get_connection


class ErroEmail(Exception):
    """Falha com mensagem já pronta para mostrar ao usuário."""


def configurado():
    return bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD)


def enviar(destinatarios, assunto, corpo, anexos, remetente=None):
    """Envia uma mensagem separada para cada destinatário, reaproveitando a conexão.

    ``anexos`` é uma lista de tuplas (nome, conteúdo em bytes, tipo MIME).
    ``remetente`` sobrepõe o remetente padrão só neste envio.
    Devolve uma lista de resultados: {"email", "ok", "erro"}.
    """
    conexao = get_connection()
    try:
        conexao.open()
    except Exception as exc:
        raise ErroEmail(_mensagem_conexao(exc)) from exc

    de = remetente or settings.DEFAULT_FROM_EMAIL
    resultados = []
    try:
        for email in destinatarios:
            mensagem = EmailMessage(
                assunto, corpo, de, [email]
            )
            for nome, conteudo, tipo in anexos:
                mensagem.attach(_anexo(nome, conteudo, tipo))
            try:
                conexao.send_messages([mensagem])
                resultados.append({"email": email, "ok": True, "erro": ""})
            except Exception as exc:
                resultados.append({"email": email, "ok": False, "erro": str(exc)[:300]})
    finally:
        try:
            conexao.close()
        except Exception:
            pass
    return resultados


def enviar_um(destinatarios, assunto, corpo, copia=None, anexos=None):
    """Envia uma única mensagem para todos os destinatários (tela Gmail)."""
    conexao = get_connection()
    try:
        conexao.open()
    except Exception as exc:
        raise ErroEmail(_mensagem_conexao(exc)) from exc
    try:
        mensagem = EmailMessage(
            assunto,
            corpo,
            settings.DEFAULT_FROM_EMAIL,
            destinatarios,
            cc=copia or None,
        )
        for nome, conteudo, tipo in anexos or []:
            mensagem.attach(_anexo(nome, conteudo, tipo))
        conexao.send_messages([mensagem])
    except Exception as exc:
        raise ErroEmail(
            "O servidor não aceitou a mensagem: " + (str(exc)[:300] or "erro desconhecido")
        ) from exc
    finally:
        try:
            conexao.close()
        except Exception:
            pass


def _anexo(nome, conteudo, tipo):
    # base64 em todos os anexos: em 7bit o serializador acrescenta um \n final
    # e o arquivo chegaria diferente do original.
    parte = MIMEPart()
    principal, _, subtipo = (tipo or "application/octet-stream").partition("/")
    parte.set_content(
        conteudo,
        maintype=principal or "application",
        subtype=subtipo or "octet-stream",
        disposition="attachment",
        filename=_nome_seguro(nome),
        cte="base64",
    )
    return parte


def _nome_seguro(nome):
    return Path(str(nome or "anexo")).name[:200] or "anexo"


def _mensagem_conexao(exc):
    texto = str(exc)
    baixo = texto.lower()
    if "authentication" in baixo or " 535" in texto or texto.startswith("535") or " 534" in texto:
        return (
            "O servidor recusou o usuário ou a senha. Confira EMAIL_HOST_USER e "
            "EMAIL_HOST_PASSWORD no .env (no Gmail, use uma senha de app)."
        )
    if "timed out" in baixo or "timeout" in baixo:
        return (
            "O servidor de e-mail não respondeu a tempo. Confira a conexão e tente de novo."
        )
    return f"Não foi possível conectar ao servidor de e-mail: {texto}"
