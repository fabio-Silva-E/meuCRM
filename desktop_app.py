"""Aplicativo desktop FabioConnect CRM (Django em janela WebView local)."""
from __future__ import annotations

import os
import socket
import sys
import threading
from pathlib import Path
from tkinter import Tk, StringVar, messagebox
from tkinter import ttk
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
from socketserver import ThreadingMixIn

BASE_DIR = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else BASE_DIR
os.environ.setdefault(
    "FABIOCONNECT_DB_PATH",
    str(APP_DIR / "core" / "database" / "produtores.db"),
)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from core.licenciamento import obter_machine_id, validar_licenca

PASTA_DADOS = Path(os.environ.get("APPDATA", Path.home())) / "FabioConnectCRM"
ARQUIVO_LICENCA = PASTA_DADOS / "licenca.key"
ARQUIVO_ENV = PASTA_DADOS / ".env"

MODELO_ENV = """\
# Configurações do FabioConnect CRM.
# Preencha o que for usar e reabra o aplicativo.

# E-mail (tela E-mail). No Gmail, use uma senha de app.
# EMAIL_HOST_USER=seuemail@gmail.com
# EMAIL_HOST_PASSWORD=senha-de-app-do-google
# EMAIL_REMETENTE=FabioConnect CRM <seuemail@gmail.com>
# EMAIL_HOST=smtp.gmail.com
# EMAIL_PORT=587

# WhatsApp (Cloud API da Meta)
# WHATSAPP_ACCESS_TOKEN=
# WHATSAPP_WABA_ID=
# WHATSAPP_PHONE_NUMBER_ID=

# Login com Google (opcional)
# GOOGLE_LOGIN_ATIVO=0
# GOOGLE_CLIENT_ID=
# GOOGLE_CLIENT_SECRET=
# GOOGLE_DEVICE_CLIENT_ID=
# GOOGLE_DEVICE_CLIENT_SECRET=
# GOOGLE_EMAILS_PERMITIDOS=

# Admin nesta máquina (só a do dono)
# FABIOCONNECT_ADMIN=0
"""


def _preparar_env():
    """Cria o modelo de .env no APPDATA; nunca sobrescreve o que já existe."""
    try:
        PASTA_DADOS.mkdir(parents=True, exist_ok=True)
        if not ARQUIVO_ENV.exists():
            ARQUIVO_ENV.write_text(MODELO_ENV, encoding="utf-8")
    except OSError:
        pass


class ServidorThreaded(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class HandlerSilencioso(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass


def _licenca_salva_valida() -> bool:
    try:
        ok, _ = validar_licenca(ARQUIVO_LICENCA.read_text(encoding="utf-8"))
        return ok
    except OSError:
        return False


def solicitar_ativacao() -> bool:
    """Exibe o Machine ID e permite colar/salvar a licença emitida pelo gerador."""
    if _licenca_salva_valida():
        return True

    janela = Tk()
    janela.title("Ativar FabioConnect CRM")
    janela.geometry("560x300")
    janela.resizable(False, False)
    janela.configure(padx=22, pady=18)
    resultado = {"ativado": False}
    machine_id = obter_machine_id()
    licenca_var = StringVar()

    ttk.Label(janela, text="FabioConnect CRM", font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(
        janela,
        text="Prospecção, relacionamento e comunicação comercial",
        wraplength=500,
    ).pack(anchor="w", pady=(2, 16))
    ttk.Label(janela, text="Machine ID — informe este código ao emitir a licença:").pack(anchor="w")
    linha_id = ttk.Frame(janela)
    linha_id.pack(fill="x", pady=(4, 12))
    campo_id = ttk.Entry(linha_id)
    campo_id.insert(0, machine_id)
    campo_id.configure(state="readonly")
    campo_id.pack(side="left", fill="x", expand=True)

    def copiar_id():
        janela.clipboard_clear()
        janela.clipboard_append(machine_id)
        janela.update()

    ttk.Button(linha_id, text="Copiar ID", command=copiar_id).pack(side="left", padx=(8, 0))
    ttk.Label(janela, text="Chave de ativação:").pack(anchor="w")
    ttk.Entry(janela, textvariable=licenca_var).pack(fill="x", pady=(4, 14))

    def ativar():
        chave = licenca_var.get().strip()
        valido, motivo = validar_licenca(chave, machine_id)
        if not valido:
            messagebox.showerror("Ativação não concluída", motivo, parent=janela)
            return
        try:
            PASTA_DADOS.mkdir(parents=True, exist_ok=True)
            ARQUIVO_LICENCA.write_text(chave, encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Erro ao salvar", f"Não foi possível salvar a ativação: {exc}", parent=janela)
            return
        resultado["ativado"] = True
        messagebox.showinfo("FabioConnect CRM ativado", motivo, parent=janela)
        janela.destroy()

    botoes = ttk.Frame(janela)
    botoes.pack(fill="x")
    ttk.Button(botoes, text="Ativar e abrir", command=ativar).pack(side="right")
    janela.protocol("WM_DELETE_WINDOW", janela.destroy)
    janela.mainloop()
    return resultado["ativado"]


def _iniciar_django():
    caminho_banco = Path(os.environ["FABIOCONNECT_DB_PATH"])
    if not caminho_banco.is_file():
        raise FileNotFoundError(
            "Banco de dados não encontrado em:\n"
            f"{caminho_banco}\n\n"
            "Coloque o arquivo produtores.db em core/database ao lado do aplicativo."
        )

    import django

    django.setup()
    from django.core.management import call_command
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application

    # Garante as tabelas internas do Django e as tabelas gerenciadas do app.
    call_command("migrate", interactive=False, verbosity=0)
    return StaticFilesHandler(get_wsgi_application())


def abrir_aplicativo():
    try:
        import webview
    except ImportError as exc:
        messagebox.showerror(
            "Componente desktop ausente",
            "Instale as dependências do projeto com:\n\n"
            "python -m pip install -r requirements.txt\n\n"
            "O FabioConnect CRM usa pywebview e o WebView2 do Windows.",
        )
        raise SystemExit(1) from exc

    try:
        application = _iniciar_django()
        servidor = make_server(
            "127.0.0.1", 0, application,
            server_class=ServidorThreaded,
            handler_class=HandlerSilencioso,
        )
    except Exception as exc:
        messagebox.showerror("Não foi possível iniciar", str(exc))
        raise SystemExit(1) from exc

    thread_servidor = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread_servidor.start()
    porta = servidor.server_address[1]
    webview.create_window(
        "FabioConnect CRM",
        f"http://127.0.0.1:{porta}/",
        width=1440,
        height=900,
        min_size=(1024, 680),
    )
    try:
        webview.start()
    finally:
        servidor.shutdown()
        servidor.server_close()


def main():
    _preparar_env()
    if not solicitar_ativacao():
        return
    abrir_aplicativo()


if __name__ == "__main__":
    main()
