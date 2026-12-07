"""Controle local do envio via WhatsApp Web Selenium."""
import re
import threading
import time
import shutil
from datetime import timedelta

_lock = threading.RLock()
_trava_verificacao = threading.Lock()
_VALIDADE_CACHE = timedelta(days=30)
_URL_VERIFICACAO = "https://web.whatsapp.com/send?phone=55{numero}"
_estado = {
    "status": "desconectado",
    "mensagem": "Conecte o WhatsApp Web para iniciar.",
    "logs": [],
    "job_id": None,
}


def _log(mensagem):
    with _lock:
        _estado["logs"].append({"hora": time.strftime("%H:%M:%S"), "mensagem": str(mensagem)})
        _estado["logs"] = _estado["logs"][-300:]


def estado():
    with _lock:
        return {**_estado, "logs": list(_estado["logs"])}


def conectar():
    from . import whatsapp

    with _lock:
        if _estado["status"] == "conectando":
            return False, "O navegador já está sendo aberto."
        if _estado["status"] == "enviando":
            return False, "Aguarde o envio atual terminar antes de reconectar."
        _estado.update(status="conectando", mensagem="Abrindo WhatsApp Web no Chrome…")
    _log("Abrindo o perfil local do WhatsApp Web.")
    try:
        navegador = whatsapp.iniciar_driver()
        try:
            navegador.execute_cdp_cmd("Page.bringToFront", {})
        except Exception:
            pass
    except Exception as exc:
        with _lock:
            _estado.update(status="erro", mensagem=f"Não foi possível abrir o Chrome: {exc}")
        _log(f"Erro ao abrir o navegador: {exc}")
        return False, str(exc)
    with _lock:
        _estado.update(status="conectado", mensagem="WhatsApp Web aberto. Se aparecer o QR, escaneie-o no celular.")
    _log("WhatsApp Web aberto. Faça a leitura do QR code, se solicitado.")
    return True, _estado["mensagem"]


def abrir_conversas():
    """Abre ou traz para frente o Chrome do envio local, com a mesma sessão salva."""
    from . import whatsapp

    with _lock:
        if _estado["status"] == "conectando":
            return False, "O navegador já está sendo aberto."
    navegador = whatsapp.get_driver()
    if navegador is not None:
        try:
            navegador.current_url
        except Exception:
            navegador = None
    if navegador is None:
        return conectar()
    try:
        navegador.switch_to.window(navegador.window_handles[0])
    except Exception:
        pass
    try:
        navegador.execute_cdp_cmd("Page.bringToFront", {})
    except Exception:
        pass
    _log("WhatsApp Web da sessão do envio local trazido para frente.")
    return True, "WhatsApp Web aberto com a sessão do envio local."


def fechar():
    from . import whatsapp

    with _lock:
        if _estado["status"] in {"conectando", "enviando"}:
            return False, "Aguarde a conexão ou o envio terminar antes de fechar o navegador."
        try:
            whatsapp.fechar_driver()
        except Exception as exc:
            _estado.update(status="erro", mensagem=f"Não foi possível fechar o WhatsApp Web: {exc}")
            _log(_estado["mensagem"])
            return False, _estado["mensagem"]
        _estado.update(status="desconectado", mensagem="Navegador do WhatsApp Web fechado.", job_id=None)
    _log("Navegador do WhatsApp Web fechado pelo usuário.")
    return True, _estado["mensagem"]


def iniciar_envio(envios, pasta_raiz):
    from . import whatsapp

    driver = whatsapp.get_driver()
    if driver is None:
        return False, "Conecte o WhatsApp Web antes de iniciar o envio."
    try:
        driver.current_url  # detecta uma janela do Chrome que foi fechada manualmente
    except Exception:
        return False, "A janela do WhatsApp Web foi fechada. Conecte novamente."

    with _lock:
        if _estado["status"] == "enviando":
            return False, "Já existe um envio em andamento."
        job_id = str(int(time.time() * 1000))
        _estado.update(
            status="enviando",
            mensagem="Envio em andamento.",
            logs=[],
            job_id=job_id,
        )

    def executar():
        from .envio import iniciar_envio_whatsapp

        try:
            iniciar_envio_whatsapp(envios, callback_log=_log)
            with _lock:
                _estado.update(status="concluido", mensagem="Processamento finalizado.")
            _log("Processamento finalizado.")
        except Exception as exc:
            with _lock:
                _estado.update(status="erro", mensagem=f"Falha no envio: {exc}")
            _log(f"Falha no envio: {exc}")
        finally:
            shutil.rmtree(pasta_raiz, ignore_errors=True)

    threading.Thread(target=executar, name=f"whatsapp-web-{job_id}", daemon=True).start()
    return True, job_id


# =========================
# TELEFONE TEM WHATSAPP?
# =========================

class TelefoneInvalido(ValueError):
    """O telefone informado não tem DDD + número."""


class WhatsappIndisponivel(RuntimeError):
    """Não dá para consultar agora (navegador fechado, enviando etc.)."""


class ErroVerificacao(RuntimeError):
    """A consulta ao WhatsApp Web falhou."""


def normalizar_telefone(valor):
    """
    Devolve o número como DDD + telefone (10 ou 11 dígitos), sem DDI.

    Aceita os formatos que aparecem no banco ("11999998888",
    "(11) 99999-8888", "5511999998888").
    """
    digitos = re.sub(r"\D", "", str(valor or ""))
    if len(digitos) in (12, 13) and digitos.startswith("55"):
        digitos = digitos[2:]
    if len(digitos) not in (10, 11):
        raise TelefoneInvalido("O telefone precisa ter DDD e número (10 ou 11 dígitos).")
    ddd = int(digitos[:2])
    if not 11 <= ddd <= 99:
        raise TelefoneInvalido(f"DDD {digitos[:2]} inválido.")
    if set(digitos[2:]) == {"0"}:
        raise TelefoneInvalido("O telefone informado é inválido.")
    return digitos


def verificar_numero(telefone, forcar=False):
    """
    Consulta no WhatsApp Web (mesma janela já conectada) se o número existe.

    O resultado fica em cache por 30 dias na tabela whatsappcheck. A consulta
    abre uma aba nova, espera o WhatsApp responder e fecha a aba, sem mexer na
    conversa que estiver aberta.
    """
    from django.utils import timezone

    from .models import WhatsappCheck

    numero = normalizar_telefone(telefone)

    if not forcar:
        registro = WhatsappCheck.objects.filter(telefone=numero).first()
        if registro and timezone.now() - registro.verificado_em <= _VALIDADE_CACHE:
            return {
                "telefone": numero,
                "tem_whatsapp": registro.tem_whatsapp,
                "cache": True,
                "verificado_em": registro.verificado_em.isoformat(),
            }

    from . import whatsapp

    with _lock:
        if _estado["status"] in {"conectando", "enviando"}:
            raise WhatsappIndisponivel(
                "Aguarde a conexão ou o envio atual terminar para verificar números."
            )
    navegador = whatsapp.get_driver()
    if navegador is None:
        raise WhatsappIndisponivel(
            "Conecte o WhatsApp Web em 'WhatsApp Web (local)' antes de verificar números."
        )
    try:
        navegador.current_url
    except Exception as exc:
        raise WhatsappIndisponivel(
            "A janela do WhatsApp Web foi fechada. Conecte novamente."
        ) from exc

    if not _trava_verificacao.acquire(timeout=90):
        raise WhatsappIndisponivel(
            "Outra verificação está em andamento. Tente de novo em instantes."
        )
    try:
        tem_whatsapp = _consultar_whatsapp(navegador, numero)
    finally:
        _trava_verificacao.release()

    registro, _criado = WhatsappCheck.objects.update_or_create(
        telefone=numero, defaults={"tem_whatsapp": tem_whatsapp}
    )
    return {
        "telefone": numero,
        "tem_whatsapp": tem_whatsapp,
        "cache": False,
        "verificado_em": registro.verificado_em.isoformat(),
    }


def _consultar_whatsapp(navegador, numero):
    from selenium.common.exceptions import WebDriverException

    janelas = list(navegador.window_handles)
    try:
        navegador.switch_to.new_window("tab")
    except WebDriverException as exc:
        raise ErroVerificacao(f"Não foi possível abrir uma aba no Chrome: {exc}") from exc
    try:
        navegador.get(_URL_VERIFICACAO.format(numero=numero))
        return _aguardar_resposta(navegador)
    except (ErroVerificacao, WhatsappIndisponivel):
        raise
    except Exception as exc:
        raise ErroVerificacao(
            f"O WhatsApp Web não respondeu à consulta do número {numero}: {exc}"
        ) from exc
    finally:
        try:
            navegador.close()
            if janelas:
                navegador.switch_to.window(janelas[-1])
        except Exception:
            pass


def _aguardar_resposta(navegador, tempo=25):
    limite = time.monotonic() + tempo
    while time.monotonic() < limite:
        if _qr_visivel(navegador):
            raise WhatsappIndisponivel(
                "O WhatsApp Web está sem sessão. Escaneie o QR code em "
                "'WhatsApp Web (local)' e tente de novo."
            )
        if _numero_invalido(navegador):
            return False
        if _conversa_aberta(navegador):
            # O aviso de número inválido pode aparecer sobre a conversa vazia:
            # confirma de novo antes de dizer que o número existe.
            time.sleep(1.5)
            return not _numero_invalido(navegador)
        time.sleep(0.5)
    raise ErroVerificacao(
        "O WhatsApp Web não terminou a consulta. Tente novamente."
    )


def _executar_js(navegador, script):
    try:
        return bool(navegador.execute_script(script))
    except Exception:
        # durante a navegação o contexto some; a próxima volta tenta de novo
        return False


def _qr_visivel(navegador):
    return _executar_js(
        navegador,
        """
        if (document.querySelector("canvas[aria-label]")) return true;
        const texto = (document.body ? document.body.innerText : "").toLowerCase();
        return texto.includes("conectar um aparelho")
            || texto.includes("link with device")
            || texto.includes("escaneie o código");
        """,
    )


def _numero_invalido(navegador):
    return _executar_js(
        navegador,
        """
        return [...document.querySelectorAll("[role='dialog'],[role='alertdialog']")]
            .filter(d => d.offsetParent !== null)
            .some(d => {
                const texto = (d.innerText || "").toLowerCase();
                // WhatsApp mostra "O número +55 ... não está no WhatsApp."
                if (texto.includes("não está no whatsapp")
                    || texto.includes("nao esta no whatsapp")
                    || texto.includes("isn't on whatsapp")
                    || texto.includes("is not on whatsapp")) {
                    return true;
                }
                return (texto.includes("inválido") || texto.includes("invalid"))
                    && (texto.includes("telefone") || texto.includes("phone"));
            });
        """,
    )


def _conversa_aberta(navegador):
    return _executar_js(
        navegador,
        """
        const seletores = [
            "[data-testid='conversation-compose-box-input']",
            "footer div[contenteditable='true']",
            "div[contenteditable='true'][data-tab='10']",
        ];
        return seletores.some(s =>
            [...document.querySelectorAll(s)].some(e => e.offsetParent !== null)
        );
        """,
    )
