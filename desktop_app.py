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
PASTA_WEBVIEW = PASTA_DADOS / "webview"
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


class ApiAplicativos:
    """Métodos que as telas do Django chamam pela ponte do pywebview."""

    LARGURA_SIDEBAR_CSS = 240

    def __init__(self, url_aplicativo):
        self._janela = None
        self._url_aplicativo = url_aplicativo

    def vincular(self, janela):
        self._janela = janela
        janela.events.moved += self._janela_principal_movida
        janela.events.resized += self._janela_principal_redimensionada
        janela.events.minimized += self._whatsapp_minimizar
        janela.events.restored += self._whatsapp_restaurar
        janela.events.maximized += self._whatsapp_restaurar
        janela.events.closed += self._fechar_whatsapp

    def abrir_whatsapp_web(self):
        """Abre o WhatsApp Web no Chrome do envio local, com a mesma sessão salva."""
        if self._janela is None:
            return {"ok": False, "mensagem": "A janela do aplicativo não está disponível."}
        navegador = self._driver_whatsapp()
        if navegador is not None:
            self._posicionar_conversas(navegador)
            self._trazer_conversas_para_frente(navegador)
            return {"ok": True, "mensagem": "WhatsApp Web aberto com a sessão do envio local."}
        threading.Thread(
            target=self._abrir_conversas, name="whatsapp-conversas", daemon=True
        ).start()
        return {
            "ok": True,
            "mensagem": "Abrindo o WhatsApp Web com a sessão do envio local…",
        }

    def _abrir_conversas(self):
        from core import whatsapp_web_service

        try:
            whatsapp_web_service.abrir_conversas()
        except Exception:
            pass
        navegador = self._driver_whatsapp()
        if navegador is not None:
            self._posicionar_conversas(navegador)
            self._trazer_conversas_para_frente(navegador)

    def _driver_whatsapp(self):
        from core import whatsapp

        navegador = whatsapp.get_driver()
        if navegador is None:
            return None
        try:
            navegador.current_url  # detecta a janela do Chrome fechada manualmente
        except Exception:
            return None
        return navegador

    def _posicionar_conversas(self, navegador=None):
        navegador = navegador or self._driver_whatsapp()
        if navegador is None:
            return
        try:
            x, y, largura, altura = self._geometria_whatsapp()
            navegador.set_window_rect(x=x, y=y, width=largura, height=altura)
        except Exception:
            pass

    def _trazer_conversas_para_frente(self, navegador=None):
        navegador = navegador or self._driver_whatsapp()
        if navegador is None:
            return
        try:
            navegador.execute_cdp_cmd("Page.bringToFront", {})
        except Exception:
            pass

    def _janela_principal_movida(self, *_):
        self._posicionar_conversas()

    def _janela_principal_redimensionada(self, *_):
        self._posicionar_conversas()

    def _whatsapp_minimizar(self, *_):
        navegador = self._driver_whatsapp()
        if navegador is None:
            return
        try:
            navegador.minimize_window()
        except Exception:
            pass

    def _whatsapp_restaurar(self, *_):
        self._posicionar_conversas()

    def _fechar_whatsapp(self, *_):
        from core import whatsapp

        if whatsapp.get_driver() is None:
            return
        try:
            whatsapp.fechar_driver()
        except Exception:
            pass

    def _geometria_whatsapp(self):
        """Área de conteúdo da janela principal em pixels lógicos, com o menu visível."""
        area = self._area_cliente_janela_principal()
        if area is not None:
            x, y, largura, altura, escala = area
            escala = escala or 1.0
            sidebar = int(round(self.LARGURA_SIDEBAR_CSS * escala))
            if sidebar <= 0 or sidebar >= largura - int(round(240 * escala)):
                sidebar = 0
            return (
                round((x + sidebar) / escala),
                round(y / escala),
                max(240, round((largura - sidebar) / escala)),
                max(200, round(altura / escala)),
            )
        janela = self._janela
        largura_janela = int(janela.width)
        return (
            int(janela.x) + self.LARGURA_SIDEBAR_CSS,
            int(janela.y) + 32,
            max(240, largura_janela - self.LARGURA_SIDEBAR_CSS),
            max(200, int(janela.height) - 32),
        )

    def _area_cliente_janela_principal(self):
        """(x, y, largura, altura, escala_dpi) do cliente da janela principal."""
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            pid_alvo = ctypes.windll.kernel32.GetCurrentProcessId()
            candidatos = []
            prototipo = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def visitar(hwnd, _param):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value != pid_alvo:
                    return True
                retangulo = wintypes.RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(retangulo)):
                    return True
                largura = retangulo.right - retangulo.left
                altura = retangulo.bottom - retangulo.top
                if largura > 0 and altura > 0:
                    candidatos.append((largura * altura, hwnd))
                return True

            callback = prototipo(visitar)
            user32.EnumWindows(callback, 0)
            if not candidatos:
                return None
            hwnd = max(candidatos)[1]

            ponto = wintypes.POINT(0, 0)
            if not user32.ClientToScreen(hwnd, ctypes.byref(ponto)):
                return None
            cliente = wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(cliente)):
                return None
            if cliente.right <= 0 or cliente.bottom <= 0:
                return None

            escala = 1.0
            if hasattr(user32, "GetDpiForWindow"):
                dpi = user32.GetDpiForWindow(hwnd)
                if dpi:
                    escala = dpi / 96.0
            return ponto.x, ponto.y, cliente.right, cliente.bottom, escala
        except Exception:
            return None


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
    try:
        PASTA_WEBVIEW.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    url_aplicativo = f"http://127.0.0.1:{porta}/"
    api = ApiAplicativos(url_aplicativo)
    janela = webview.create_window(
        "FabioConnect CRM",
        url_aplicativo,
        width=1440,
        height=900,
        min_size=(1024, 680),
        js_api=api,
    )
    api.vincular(janela)
    try:
        # private_mode=False + storage_path mantém o login do WhatsApp Web salvo.
        webview.start(private_mode=False, storage_path=str(PASTA_WEBVIEW))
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
