"""
Cliente mínimo da WhatsApp Cloud API (Graph API da Meta), só com a biblioteca padrão.

As credenciais vêm de config/settings.py (que lê variáveis de ambiente / .env).
"""
import json
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

# Códigos de erro da Meta que significam "tente de novo mais tarde".
CODIGOS_TRANSITORIOS = {1, 2, 4, 17, 131000, 131016, 131057, 133004, 133016}
# Limite de taxa / de mensagens: o worker deve parar e esperar, não insistir.
CODIGOS_LIMITE = {80007, 130429, 131048, 131056, 133016}
# Token inválido/expirado ou sem permissão: pausa tudo.
CODIGOS_AUTENTICACAO = {0, 10, 190, 200, 368}


class WhatsAppError(Exception):
    def __init__(self, mensagem, codigo=None, http_status=None, subcodigo=None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.codigo = codigo
        self.subcodigo = subcodigo
        self.http_status = http_status

    @property
    def transitorio(self):
        return (
            self.codigo in CODIGOS_TRANSITORIOS
            or self.http_status is None  # falha de rede
            or (self.http_status or 0) >= 500
        )

    @property
    def limite(self):
        return self.codigo in CODIGOS_LIMITE or self.http_status == 429

    @property
    def autenticacao(self):
        return self.http_status in (401, 403) or self.codigo in CODIGOS_AUTENTICACAO


def configurado():
    return bool(settings.WHATSAPP_ACCESS_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID)


def _requisicao(metodo, caminho, corpo=None, params=None, timeout=20):
    if not settings.WHATSAPP_ACCESS_TOKEN:
        raise WhatsAppError(
            "WHATSAPP_ACCESS_TOKEN não configurado.", codigo=190, http_status=401
        )
    url = f"{settings.WHATSAPP_GRAPH_URL}/{settings.WHATSAPP_GRAPH_VERSION}/{caminho}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    req = urllib.request.Request(url, data=dados, method=metodo)
    req.add_header("Authorization", f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}")
    if dados is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            erro = json.loads(e.read().decode("utf-8")).get("error", {})
        except Exception:
            erro = {}
        detalhe = (erro.get("error_data") or {}).get("details")
        msg = erro.get("message") or f"HTTP {e.code}"
        if detalhe:
            msg = f"{msg} — {detalhe}"
        raise WhatsAppError(
            msg,
            codigo=erro.get("code"),
            subcodigo=erro.get("error_subcode"),
            http_status=e.code,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WhatsAppError(f"Falha de rede: {e}", http_status=None)


def enviar_template(telefone, nome_template, idioma, componentes=None):
    """Envia um template aprovado. Devolve o wamid da mensagem."""
    if not settings.WHATSAPP_PHONE_NUMBER_ID:
        raise WhatsAppError(
            "WHATSAPP_PHONE_NUMBER_ID não configurado.", codigo=190, http_status=401
        )
    template = {"name": nome_template, "language": {"code": idioma}}
    if componentes:
        template["components"] = componentes
    resp = _requisicao(
        "POST",
        f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
        {
            "messaging_product": "whatsapp",
            "to": telefone,
            "type": "template",
            "template": template,
        },
    )
    mensagens = resp.get("messages") or []
    return mensagens[0].get("id", "") if mensagens else ""


def listar_templates(somente_aprovados=True):
    """Templates da WABA (precisa de WHATSAPP_WABA_ID)."""
    if not settings.WHATSAPP_WABA_ID:
        raise WhatsAppError("WHATSAPP_WABA_ID não configurado.", codigo=190, http_status=401)
    params = {
        "fields": "name,language,status,category,components",
        "limit": 100,
    }
    if somente_aprovados:
        params["status"] = "APPROVED"
    resp = _requisicao(
        "GET", f"{settings.WHATSAPP_WABA_ID}/message_templates", params=params
    )
    return resp.get("data", [])
