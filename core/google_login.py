"""
Login com Google.

Dois caminhos, porque o aplicativo desktop não consegue abrir a tela de
consentimento dentro da própria janela (o Google bloqueia WebViews embutidos):

- dispositivo: o aplicativo pede um código ao Google, o usuário digita esse
  código no navegador do sistema e o aplicativo consulta até a conta ser
  aprovada. Funciona no desktop e também no navegador.
- navegador: redirecionamento OAuth normal, só quando o endereço de retorno
  configurado bate com a página aberta.

O login é opcional: o acesso automático como operador continua. Quem entra com
o Google passa a usar a própria conta, e só e-mails/domínios autorizados no
.env conseguem entrar.
"""
from __future__ import annotations

import base64
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.urls import reverse

ESCOPO = "openid email profile"
URL_DISPOSITIVO = "https://oauth2.googleapis.com/device/code"
URL_TOKEN = "https://oauth2.googleapis.com/token"
URL_AUTORIZACAO = "https://accounts.google.com/o/oauth2/v2/auth"
EMISSORES = {"accounts.google.com", "https://accounts.google.com"}
TEMPO_LIMITE = 15


class ErroGoogle(Exception):
    """Falha com mensagem já pronta para mostrar ao usuário."""


# ----------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------
def emails_permitidos():
    return [item for item in settings.GOOGLE_EMAILS_PERMITIDOS if item]


def navegador_habilitado():
    return settings.GOOGLE_LOGIN_ATIVO and bool(
        settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET
    )


def dispositivo_habilitado():
    return settings.GOOGLE_LOGIN_ATIVO and bool(
        settings.GOOGLE_DEVICE_CLIENT_ID and settings.GOOGLE_DEVICE_CLIENT_SECRET
    )


def login_habilitado():
    """Só aparece a opção quando há credenciais e ao menos um e-mail autorizado."""
    return bool(emails_permitidos()) and (navegador_habilitado() or dispositivo_habilitado())


def email_permitido(email):
    """
    Entrada com "@" compara o e-mail inteiro; sem "@" libera o domínio.
    Ex.: "fulano@gmail.com, empresa.com.br" libera só esse Gmail e todo o domínio.
    """
    email = str(email or "").strip().lower()
    if not email or "@" not in email:
        return False
    dominio = email.rsplit("@", 1)[1]
    for entrada in emails_permitidos():
        item = str(entrada).strip().lower()
        if item.startswith("@"):
            item = item[1:]
        if "@" in item:
            if item == email:
                return True
        elif item == dominio:
            return True
    return False


def uri_de_retorno(request):
    """Endereço que o Google devolve; precisa ser o mesmo cadastrado no Google Cloud."""
    return request.build_absolute_uri(reverse("core:google-retorno"))


def navegador_disponivel(request):
    """O fluxo de navegador só vale onde a página está no endereço cadastrado."""
    cadastrado = (settings.GOOGLE_REDIRECT_URI or "").strip()
    return bool(
        navegador_habilitado()
        and cadastrado
        and uri_de_retorno(request) == cadastrado
    )


# ----------------------------------------------------------------------
# Chamadas ao Google (somente biblioteca padrão)
# ----------------------------------------------------------------------
def _post(url, dados, prazo=TEMPO_LIMITE):
    corpo = urllib.parse.urlencode(dados).encode("utf-8")
    requisicao = urllib.request.Request(
        url,
        data=corpo,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "FabioConnectCRM",
        },
    )
    try:
        with urllib.request.urlopen(requisicao, timeout=prazo) as resposta:
            return json.loads(resposta.read().decode("utf-8"))
    except urllib.error.HTTPError as erro:
        try:
            return json.loads(erro.read().decode("utf-8"))
        except (ValueError, OSError):
            return {"error": "http_error", "error_description": f"HTTP {erro.code}"}
    except urllib.error.URLError as erro:
        raise ErroGoogle(
            "Não foi possível falar com o Google. Verifique a conexão com a internet."
        ) from erro
    except (TimeoutError, OSError) as erro:
        raise ErroGoogle("O Google demorou para responder. Tente de novo.") from erro
    except ValueError as erro:
        raise ErroGoogle("O Google devolveu uma resposta inesperada.") from erro


def mensagem_erro(dados):
    codigo = str(dados.get("error") or "").strip()
    descricao = str(dados.get("error_description") or "").strip()
    if codigo == "invalid_client":
        return (
            "O Google recusou as credenciais. Confira GOOGLE_CLIENT_ID/SECRET "
            "(navegador) e GOOGLE_DEVICE_CLIENT_ID/SECRET (aplicativo) no .env. "
            "O login pelo aplicativo exige um cliente do tipo "
            '"TVs e dispositivos de entrada limitada".'
        )
    if codigo == "redirect_uri_mismatch":
        return (
            "O endereço de retorno não está cadastrado no Google Cloud. "
            "Cadastre exatamente o endereço mostrado na tela de login."
        )
    if codigo == "invalid_grant":
        return "O código já foi usado ou expirou. Gere um novo código."
    if descricao:
        return f"O Google recusou o pedido ({codigo}): {descricao}"
    if codigo:
        return f"O Google recusou o pedido ({codigo})."
    return "O Google recusou o pedido."


# ----------------------------------------------------------------------
# Identificador da conta (id_token)
# ----------------------------------------------------------------------
def _json_base64(texto):
    completo = texto + "=" * (-len(texto) % 4)
    return json.loads(base64.urlsafe_b64decode(completo).decode("utf-8"))


def validar_id_token(id_token, client_id):
    """
    O id_token chega direto do endpoint de token do Google (canal autenticado),
    então basta conferir o conteúdo: emissor, público, validade e e-mail.
    """
    partes = str(id_token or "").split(".")
    if len(partes) != 3:
        raise ErroGoogle("O Google devolveu um identificador de conta inválido.")
    try:
        dados = _json_base64(partes[1])
    except (ValueError, UnicodeDecodeError) as erro:
        raise ErroGoogle("O Google devolveu um identificador de conta inválido.") from erro
    if not isinstance(dados, dict):
        raise ErroGoogle("O Google devolveu um identificador de conta inválido.")

    publico = dados.get("aud")
    if isinstance(publico, list):
        publico_confere = client_id in publico
    else:
        publico_confere = publico == client_id
    if not publico_confere:
        raise ErroGoogle("O identificador devolvido pelo Google não é deste aplicativo.")
    if dados.get("iss") not in EMISSORES:
        raise ErroGoogle("O identificador devolvido pelo Google não é confiável.")
    validade = dados.get("exp")
    if not isinstance(validade, (int, float)) or validade <= time.time():
        raise ErroGoogle("A autenticação do Google expirou. Tente de novo.")

    email = str(dados.get("email") or "").strip()
    if not email:
        raise ErroGoogle("A conta Google não informou um e-mail.")
    if dados.get("email_verified") not in (True, "true", "True"):
        raise ErroGoogle("O e-mail da conta Google não está verificado.")
    return dados


# ----------------------------------------------------------------------
# Sessão do sistema
# ----------------------------------------------------------------------
def entrar(request, dados):
    """Liga a sessão do sistema à conta Google, criando o usuário se precisar."""
    email = str(dados.get("email") or "").strip().lower()
    if not email_permitido(email):
        raise ErroGoogle(f"A conta {email} não está autorizada a usar este sistema.")

    Usuario = get_user_model()
    usuario = Usuario.objects.filter(email__iexact=email).order_by("id").first()
    if usuario is None:
        usuario = Usuario.objects.filter(username__iexact=email).order_by("id").first()
    if usuario is None:
        usuario = Usuario(
            username=email,
            email=email,
            first_name=str(dados.get("given_name") or "")[:150],
            last_name=str(dados.get("family_name") or "")[:150],
        )
        usuario.set_unusable_password()
        usuario.save()
    elif not usuario.email:
        usuario.email = email
        usuario.save(update_fields=["email"])

    if not usuario.is_active:
        raise ErroGoogle("Esta conta está desativada no sistema.")

    login(request, usuario, backend="django.contrib.auth.backends.ModelBackend")
    # Depois do login: trocar de usuário reinicia a sessão.
    request.session["google_email"] = email
    request.session["google_nome"] = str(dados.get("name") or "")[:150]
    request.session["google_login_em"] = time.time()
    return usuario


# ----------------------------------------------------------------------
# Fluxo de navegador (redirecionamento)
# ----------------------------------------------------------------------
def novo_estado(request):
    estado = secrets.token_urlsafe(32)
    request.session["google_estado"] = estado
    return estado


def url_autorizacao(uri_retorno, estado):
    parametros = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": uri_retorno,
        "response_type": "code",
        "scope": ESCOPO,
        "state": estado,
        "prompt": "select_account",
    }
    return f"{URL_AUTORIZACAO}?{urllib.parse.urlencode(parametros)}"


def trocar_codigo(codigo, uri_retorno):
    dados = _post(
        URL_TOKEN,
        {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "code": codigo,
            "grant_type": "authorization_code",
            "redirect_uri": uri_retorno,
        },
    )
    if dados.get("error"):
        raise ErroGoogle(mensagem_erro(dados))
    id_token = dados.get("id_token")
    if not id_token:
        raise ErroGoogle("O Google não devolveu o identificador da conta.")
    return validar_id_token(id_token, settings.GOOGLE_CLIENT_ID)


# ----------------------------------------------------------------------
# Fluxo de dispositivo (aplicativo desktop)
# ----------------------------------------------------------------------
def iniciar_dispositivo():
    dados = _post(
        URL_DISPOSITIVO,
        {"client_id": settings.GOOGLE_DEVICE_CLIENT_ID, "scope": ESCOPO},
    )
    if dados.get("error"):
        raise ErroGoogle(mensagem_erro(dados))
    if not dados.get("device_code") or not dados.get("user_code"):
        raise ErroGoogle("O Google não devolveu o código de acesso.")
    return {
        "device_code": dados["device_code"],
        "codigo": dados["user_code"],
        "endereco": dados.get("verification_url") or "https://www.google.com/device",
        "expira_em": int(dados.get("expires_in") or 1800),
        "intervalo": max(2, int(dados.get("interval") or 5)),
    }


def consultar_dispositivo(device_code):
    """Uma consulta. Devolve a situação ou, quando aprovado, os dados da conta."""
    dados = _post(
        URL_TOKEN,
        {
            "client_id": settings.GOOGLE_DEVICE_CLIENT_ID,
            "client_secret": settings.GOOGLE_DEVICE_CLIENT_SECRET,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
    )
    erro = dados.get("error")
    if not erro:
        id_token = dados.get("id_token")
        if not id_token:
            raise ErroGoogle("O Google não devolveu o identificador da conta.")
        return {
            "situacao": "concluido",
            "dados": validar_id_token(id_token, settings.GOOGLE_DEVICE_CLIENT_ID),
        }
    if erro == "authorization_pending":
        return {"situacao": "aguardando"}
    if erro == "slow_down":
        return {"situacao": "devagar"}
    if erro == "access_denied":
        return {"situacao": "recusado", "detail": "O acesso foi recusado na conta Google."}
    if erro == "expired_token":
        return {"situacao": "expirado", "detail": "O código expirou. Gere um novo."}
    raise ErroGoogle(mensagem_erro(dados))
