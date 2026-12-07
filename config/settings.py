"""
Configurações do projeto Django para administrar o banco produtores.db.
"""
import os
import secrets
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Lê configurações locais sem sobrescrever variáveis de ambiente. No desktop,
# o .env fica em %APPDATA%/FabioConnectCRM; no desenvolvimento, na raiz.
_arquivos_env = [
    Path(os.environ.get("APPDATA", Path.home())) / "FabioConnectCRM" / ".env",
    BASE_DIR / ".env",
]
for _env in _arquivos_env:
    if _env.exists():
        for _linha in _env.read_text(encoding="utf-8-sig").splitlines():
            _linha = _linha.strip()
            if _linha and not _linha.startswith("#") and "=" in _linha:
                _chave, _, _valor = _linha.partition("=")
                os.environ.setdefault(_chave.strip(), _valor.strip().strip("\"'"))

# ---------- Acesso ----------
# O usuário comum entra direto, sem login (usuário padrão automático).
# Desligar: FABIOCONNECT_SEM_LOGIN=0 no .env.
ACESSO_SEM_LOGIN = os.environ.get("FABIOCONNECT_SEM_LOGIN", "1").strip().lower() in {"1", "true", "sim"}
USUARIO_PADRAO = "operador"

# O /admin/ só existe na máquina do dono: rodando pelo código-fonte (manage.py)
# ou no .exe com FABIOCONNECT_ADMIN=1 em %APPDATA%\FabioConnectCRM\.env.
# Nas outras máquinas o /admin/ responde 404.
ADMIN_HABILITADO = (not getattr(sys, "frozen", False)) or (
    os.environ.get("FABIOCONNECT_ADMIN", "").strip().lower() in {"1", "true", "sim"}
)

# Chave de assinatura de sessão específica desta instalação: um segredo fixo no
# executável permitiria forjar cookies de sessão entre todas as máquinas.
def _carregar_secret_key():
    chave = os.environ.get("DJANGO_SECRET_KEY", "").strip()
    if chave:
        return chave

    pasta = Path(os.environ.get("APPDATA", Path.home())) / "FabioConnectCRM"
    arquivo = pasta / "secret.key"
    try:
        chave = arquivo.read_text(encoding="utf-8").strip()
        if chave:
            return chave
    except OSError:
        pass

    chave = secrets.token_urlsafe(64)
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(chave, encoding="utf-8")
        if os.name != "nt":
            arquivo.chmod(0o600)
    except OSError:
        pass
    return chave


SECRET_KEY = _carregar_secret_key()

# O executável roda sempre com DEBUG desligado; ligar só com FABIOCONNECT_DEBUG=1
# no .env, para investigar um problema numa instalação específica.
DEBUG = (not getattr(sys, "frozen", False)) or (
    os.environ.get("FABIOCONNECT_DEBUG", "").strip().lower() in {"1", "true", "sim"}
)

ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.AcessoSemLoginMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.admin_habilitado",
                "core.context_processors.google_login",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Mesmo banco SQLite usado por main.py e core/importar.py.
# As tabelas municipios, cnaes e estabelecimentos já existem (managed = False);
# o Django só acrescenta suas tabelas internas (usuários, sessões, log do admin).
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get(
            "FABIOCONNECT_DB_PATH",
            str(BASE_DIR / "core" / "database" / "produtores.db"),
        ),
        "OPTIONS": {
            "timeout": 30,
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Login: a página de busca e a API exigem usuário autenticado.
# Usa a tela de login do admin.
LOGIN_URL = "/admin/login/"
LOGIN_REDIRECT_URL = "/"

# ---------- Login com Google (opcional) ----------
# O acesso automático como operador continua valendo; estas credenciais só
# liberam a entrada com a própria conta Google. Sem elas, a tela de login
# explica o que falta. Nenhum segredo fica no código.
# Interruptor geral: com 0, as telas mostram só o login por e-mail e senha.
GOOGLE_LOGIN_ATIVO = os.environ.get("GOOGLE_LOGIN_ATIVO", "1").strip().lower() in {"1", "true", "sim"}
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
# Cliente do tipo "TVs e dispositivos de entrada limitada", usado pelo
# aplicativo desktop. Se não for informado, tenta o mesmo cliente do navegador.
GOOGLE_DEVICE_CLIENT_ID = os.environ.get("GOOGLE_DEVICE_CLIENT_ID", "").strip() or GOOGLE_CLIENT_ID
GOOGLE_DEVICE_CLIENT_SECRET = os.environ.get("GOOGLE_DEVICE_CLIENT_SECRET", "").strip() or GOOGLE_CLIENT_SECRET
# Quem pode entrar: e-mail completo (com "@") ou o domínio inteiro (sem "@").
GOOGLE_EMAILS_PERMITIDOS = [
    item.strip()
    for item in os.environ.get("GOOGLE_EMAILS_PERMITIDOS", "").replace(";", ",").split(",")
    if item.strip()
]
# Endereço cadastrado no Google Cloud para o retorno do fluxo de navegador.
GOOGLE_REDIRECT_URI = os.environ.get(
    "GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/auth/google/retorno/"
).strip()

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

# ---------- Disparos de WhatsApp (Cloud API da Meta) ----------
# O token NUNCA vai no código nem no banco: use variável de ambiente ou o .env.
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
# só é necessário para listar/validar os templates na página de disparos
WHATSAPP_WABA_ID = os.environ.get("WHATSAPP_WABA_ID", "")
WHATSAPP_GRAPH_VERSION = os.environ.get("WHATSAPP_GRAPH_VERSION", "v26.0")
WHATSAPP_GRAPH_URL = os.environ.get("WHATSAPP_GRAPH_URL", "https://graph.facebook.com")

# Teto de contatos enviados nas últimas 24 h (conta sem verificação: 250). 0 = sem teto.
DISPAROS_LIMITE_24H = int(os.environ.get("DISPAROS_LIMITE_24H", "250"))
# Pausa entre uma mensagem e a seguinte, em segundos.
DISPAROS_INTERVALO_SEGUNDOS = float(os.environ.get("DISPAROS_INTERVALO_SEGUNDOS", "1"))

# ---------- Envio de e-mail (SMTP) ----------
# Usado pela tela "E-mail". A senha NUNCA vai no código nem no banco.
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com").strip()
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1").strip().lower() in {"1", "true", "sim"}
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "0").strip().lower() in {"1", "true", "sim"}
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "").strip()
EMAIL_REMETENTE = os.environ.get("EMAIL_REMETENTE", "").strip()
DEFAULT_FROM_EMAIL = EMAIL_REMETENTE or EMAIL_HOST_USER or "no-reply@localhost"
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "20"))
# Anexos: limites por arquivo e no total (o Gmail aceita até ~25 MB por mensagem).
EMAIL_MAX_ARQUIVO = int(os.environ.get("EMAIL_MAX_ARQUIVO_MB", "10")) * 1024 * 1024
EMAIL_MAX_ANEXOS = int(os.environ.get("EMAIL_MAX_ANEXOS_MB", "20")) * 1024 * 1024
EMAIL_MAX_DESTINATARIOS = int(os.environ.get("EMAIL_MAX_DESTINATARIOS", "500"))

# Configuração preenchida pela tela E-mail (email.json no APPDATA) tem
# prioridade sobre o .env. O arquivo só vale quando está completo.
from config.email_config import carregar as _carregar_smtp  # noqa: E402

_smtp_salvo = _carregar_smtp()
if _smtp_salvo.get("host") and _smtp_salvo.get("usuario") and _smtp_salvo.get("senha"):
    EMAIL_HOST = _smtp_salvo["host"]
    EMAIL_PORT = _smtp_salvo["porta"]
    EMAIL_USE_TLS = _smtp_salvo["seguranca"] == "tls"
    EMAIL_USE_SSL = _smtp_salvo["seguranca"] == "ssl"
    EMAIL_HOST_USER = _smtp_salvo["usuario"]
    EMAIL_HOST_PASSWORD = _smtp_salvo["senha"]
    EMAIL_REMETENTE = _smtp_salvo["remetente"]
    DEFAULT_FROM_EMAIL = EMAIL_REMETENTE or EMAIL_HOST_USER

# ---------- Leitura da caixa de entrada (IMAP) ----------
# A tela Aplicativos > Gmail usa o mesmo usuário e a mesma senha de app do
# envio. O servidor IMAP é deduzido do SMTP (smtp.gmail.com -> imap.gmail.com)
# e pode ser trocado por EMAIL_IMAP_HOST / EMAIL_IMAP_PORT.
def _imap_do_smtp(host):
    host = (host or "").strip()
    if not host:
        return ""
    return "imap." + host[5:] if host.lower().startswith("smtp.") else "imap." + host


EMAIL_IMAP_HOST = os.environ.get("EMAIL_IMAP_HOST", "").strip() or _imap_do_smtp(EMAIL_HOST)
EMAIL_IMAP_PORT = int(os.environ.get("EMAIL_IMAP_PORT", "993"))
