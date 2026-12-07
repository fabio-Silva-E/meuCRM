# core/envio.py

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import WebDriverException

from core.whatsapp import  get_driver
import pygetwindow as gw
import win32gui
import os
import time
import pyperclip


TEMPO_ESPERA = 30          # waits selenium
TEMPO_PREVIEW = 5          # carregar preview imagens
TEMPO_PREVIEW_VIDEO = 12   # upload/preview de vídeo
TEMPO_ENVIO = 10           # upload envio whatsapp
TEMPO_ENTRE_GRUPOS = 5     # pausa próximo grupo
TEMPO_ENTRE_ANUNCIOS = 8   # pausa próxima pasta
TEMPO_REENVIO = 5          # retry erro
MAX_TENTATIVAS = 3
PASTA_BASE = os.path.join(os.getcwd(), "imgs")

EXTENSOES_IMAGEM = (".png", ".jpg", ".jpeg", ".webp")
EXTENSOES_VIDEO = (".mp4", ".mov")


class InterromperEnvios(Exception):
    """O estado do preview não permite continuar sem misturar envios."""

ARQUIVO_GRUPOS = "grupos.txt"
ARQUIVO_LOG = "envios.log"
ARQUIVO_ERROS = "erros.log"

# =========================
# LOG
# =========================

log_callback = print
def ocultar_explorer():

    try:

        janelas = gw.getWindowsWithTitle("Abrir")

        for janela in janelas:

            try:

                win32gui.ShowWindow(
                    janela._hWnd,
                    0  # SW_HIDE
                )

            except:
                pass

    except:
        pass

def set_log_callback(func):
    global log_callback
    log_callback = func

def salvar_log_envio(msg):

    with open(
        ARQUIVO_LOG,
        "a",
        encoding="utf-8"
    ) as f:

        f.write(msg + "\n")


def salvar_log_erro(msg):

    with open(
        ARQUIVO_ERROS,
        "a",
        encoding="utf-8"
    ) as f:

        f.write(msg + "\n")
# =========================
# LER GRUPOS
# =========================

def ler_grupos():

    caminho = os.path.join(
        os.getcwd(),
        ARQUIVO_GRUPOS
    )

    if not os.path.exists(caminho):
        raise Exception(
            "Arquivo grupos.txt não encontrado"
        )

    with open(caminho, "r", encoding="utf-8") as f:

        grupos = [
            linha.strip()
            for linha in f.readlines()
            if linha.strip()
        ]

    return grupos


# =========================
# BUSCAR E ABRIR CONVERSA
# =========================

def _fechar_preview_pendente(driver):
    """Fecha um preview de mídia que tenha ficado aberto após falha anterior."""
    def preview_aberto(navegador):
        return navegador.execute_script(
            """
            const vw = window.innerWidth, vh = window.innerHeight;
            return Array.from(document.querySelectorAll('[style*="blob:"]'))
              .some(el => {
                const r = el.getBoundingClientRect();
                const s = getComputedStyle(el);
                return r.width > vw * 0.35 && r.height > vh * 0.35 &&
                       s.visibility !== 'hidden' && s.display !== 'none';
              });
            """
        )

    if not preview_aberto(driver):
        return
    driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
    try:
        WebDriverWait(driver, 5).until(lambda navegador: not preview_aberto(navegador))
    except Exception as exc:
        raise InterromperEnvios(
            "Há um preview de imagem pendente no WhatsApp Web e não foi possível fechá-lo. "
            "Feche o preview aberto e inicie o envio novamente."
        ) from exc


def _preencher_busca_conversas(termo):
    driver = get_driver()
    _fechar_preview_pendente(driver)
    seletores = (
        (By.CSS_SELECTOR, "input[data-tab='3']"),
        (By.CSS_SELECTOR, "[data-testid='chat-list-search'] input"),
        (By.XPATH, "//input[contains(@placeholder, 'Pesquisar') or contains(@placeholder, 'Search')]")
    )
    search_box = None
    for by, seletor in seletores:
        campos = [
            campo for campo in driver.find_elements(by, seletor)
            if campo.is_displayed() and campo.is_enabled()
        ]
        if campos:
            search_box = campos[-1]
            break
    if search_box is None:
        raise RuntimeError("Não encontrei a busca de contatos e grupos do WhatsApp Web.")

    search_box.click()
    search_box.send_keys(Keys.CONTROL, "a")
    search_box.send_keys(Keys.DELETE)
    pyperclip.copy(str(termo))
    search_box.send_keys(Keys.CONTROL, "v")
    time.sleep(1.5)
    return driver


def _abrir_resultado_busca(localizar_resultado, esperado=None):
    driver = get_driver()
    resultado = WebDriverWait(driver, TEMPO_ESPERA).until(localizar_resultado)
    linhas = resultado.find_elements(
        By.XPATH, "ancestor-or-self::*[@data-testid='cell-frame-container'][1]"
    )
    alvo = linhas[0] if linhas else resultado
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", alvo)
    alvo.click()
    WebDriverWait(driver, TEMPO_ESPERA).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, 'button[aria-label="Anexar"]'))
    )
    if esperado:
        def conversa_selecionada(navegador):
            titulos = navegador.find_elements(
                By.CSS_SELECTOR, "[data-testid='conversation-info-header-chat-title']"
            )
            return any(
                titulo.is_displayed()
                and esperado.casefold() in (titulo.text or "").casefold()
                for titulo in titulos
            )
        WebDriverWait(driver, TEMPO_ESPERA).until(conversa_selecionada)


def abrir_grupo(grupo):
    driver = _preencher_busca_conversas(grupo)

    def localizar_grupo(navegador):
        candidatos = navegador.find_elements(By.XPATH, "//span[@title]")
        candidatos = [
            item for item in candidatos
            if item.is_displayed() and (item.get_attribute("title") or "").startswith(grupo)
        ]
        return candidatos[-1] if candidatos else False

    _abrir_resultado_busca(localizar_grupo, esperado=grupo)


def abrir_numero(numero, nome=None):
    """Troca para um contato salvo pela busca, sem navegar/recarregar."""
    numero = "".join(caractere for caractere in str(numero) if caractere.isdigit())
    nome = str(nome or "").strip()
    termo_busca = nome or numero
    driver = _preencher_busca_conversas(termo_busca)

    def localizar_numero(navegador):
        spans = navegador.find_elements(By.XPATH, "//span[@title]")
        for span in reversed(spans):
            if not span.is_displayed():
                continue
            titulo_original = (span.get_attribute("title") or "").strip()
            if nome and titulo_original.casefold() == nome.casefold():
                return span
            titulo = "".join(
                caractere for caractere in titulo_original
                if caractere.isdigit()
            )
            texto = "".join(caractere for caractere in (span.text or "") if caractere.isdigit())
            if numero and (titulo == numero or texto == numero):
                return span

        # Algumas contas mostram o contato pelo nome, embora a busca tenha
        # sido feita pelo telefone. Nesse caso, só aceita um único resultado.
        resultados = [
            item for item in navegador.find_elements(
                By.CSS_SELECTOR, "[data-testid='cell-frame-container']"
            )
            if item.is_displayed()
        ]
        if nome:
            resultados_por_nome = [
                item for item in resultados
                if nome.casefold() in (item.text or "").casefold()
            ]
            if len(resultados_por_nome) == 1:
                return resultados_por_nome[0]
            if resultados_por_nome:
                return False
        if len(resultados) == 1:
            return resultados[0]
        return False

    try:
        _abrir_resultado_busca(localizar_numero, esperado=nome or None)
    except Exception as exc:
        raise RuntimeError(
            f"Não encontrei uma conversa única para o número {numero} na busca do WhatsApp. "
            "Verifique se a conversa/contato está disponível no WhatsApp Web."
        ) from exc


# =========================
# ENVIAR FOTOS E VÍDEOS
# =========================

def _midias_da_pasta(pasta):
    return sorted(
        os.path.abspath(os.path.join(pasta, arq))
        for arq in os.listdir(pasta)
        if arq.lower().endswith(EXTENSOES_IMAGEM + EXTENSOES_VIDEO)
    )


def _localizar_composer_conversa(driver, tempo=TEMPO_ESPERA):
    def localizar(navegador):
        seletores = (
            (By.CSS_SELECTOR, "[data-testid='conversation-compose-box-input']"),
            (By.XPATH, "//footer//*[@contenteditable='true']"),
            (By.XPATH, "//div[@contenteditable='true' and @data-tab='10']"),
        )
        for by, seletor in seletores:
            campos = [
                campo for campo in navegador.find_elements(by, seletor)
                if campo.is_displayed() and campo.is_enabled()
            ]
            if campos:
                return campos[-1]
        return False

    return WebDriverWait(driver, tempo).until(localizar)


def enviar_texto(texto):

    driver = get_driver()
    texto = (texto or "").strip()

    if not texto:
        raise RuntimeError("A mensagem de texto está vazia.")

    composer = _localizar_composer_conversa(driver)
    driver.execute_script("arguments[0].focus();", composer)
    driver.execute_script("arguments[0].click();", composer)
    composer.send_keys(Keys.CONTROL, "a")
    composer.send_keys(Keys.DELETE)
    pyperclip.copy(texto)
    composer.send_keys(Keys.CONTROL, "v")
    texto_normalizado = " ".join(texto.split())
    WebDriverWait(driver, TEMPO_ESPERA).until(
        lambda navegador: texto_normalizado in " ".join(
            (navegador.execute_script(
                "return arguments[0].innerText || arguments[0].textContent || '';",
                composer,
            ) or "").split()
        )
    )
    composer.send_keys(Keys.ENTER)
    time.sleep(1)
    log_callback("✅ Mensagem de texto enviada.")


def enviar_midia(pasta, legenda=None):

    driver = get_driver()
    legenda = (legenda or "").strip()

    midias = _midias_da_pasta(pasta)

    if not midias:

        log_callback(
            f"⚠️ Nenhuma foto ou vídeo em {pasta}"
        )

        return

    tem_video = any(midia.lower().endswith(EXTENSOES_VIDEO) for midia in midias)
    tem_imagem = any(midia.lower().endswith(EXTENSOES_IMAGEM) for midia in midias)

    # Para os envios com TXT, o fluxo solicitado é escrever a mensagem no
    # composer da conversa antes de abrir o seletor de mídia.
    if legenda:
        composer = _localizar_composer_conversa(driver)
        driver.execute_script("arguments[0].focus();", composer)
        driver.execute_script("arguments[0].click();", composer)
        composer.send_keys(Keys.CONTROL, "a")
        composer.send_keys(Keys.DELETE)
        pyperclip.copy(legenda)
        composer.send_keys(Keys.CONTROL, "v")
        legenda_normalizada = " ".join(legenda.split())
        WebDriverWait(driver, TEMPO_ESPERA).until(
            lambda navegador: legenda_normalizada in " ".join(
                (navegador.execute_script(
                    "return arguments[0].innerText || arguments[0].textContent || '';",
                    composer,
                ) or "").split()
            )
        )
        log_callback("📝 Legenda inserida no campo da conversa antes da mídia.")

    # =========================
    # ABRIR MENU ANEXO
    # =========================

    attach_btn = WebDriverWait(driver, TEMPO_ESPERA).until(
        EC.element_to_be_clickable(
            (By.CSS_SELECTOR, 'button[aria-label="Anexar"]')
        )
    )

    try:
        attach_btn.click()
    except WebDriverException:
        # O composer do WhatsApp Web sobrepõe um <span> ao botão e o clique
        # nativo é interceptado; o clique via JS dispara o handler do botão.
        driver.execute_script("arguments[0].click();", attach_btn)
    time.sleep(1)

    # =========================
    # MENU DE ANEXO: FOTOS E VÍDEOS
    # =========================

    if tem_video and not tem_imagem:
        rotulos_menu = ("Vídeos", "Fotos e vídeos")
    else:
        rotulos_menu = ("Fotos e vídeos", "Fotos")

    def localizar_opcao_midia(navegador):
        for rotulo in rotulos_menu:
            opcoes = [
                elemento for elemento in navegador.find_elements(
                    By.XPATH,
                    f"//span[contains(normalize-space(.), '{rotulo}')]",
                )
                if elemento.is_displayed()
            ]
            if opcoes:
                return opcoes[-1]
        return False

    botao_midia = WebDriverWait(driver, TEMPO_ESPERA).until(localizar_opcao_midia)

    driver.execute_script(
        "arguments[0].click();",
        botao_midia
    )

    time.sleep(0.5)

    ocultar_explorer()

    time.sleep(1)

    # =========================
    # INPUT FILE
    # =========================

    file_inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
    if not file_inputs:
        raise RuntimeError("O WhatsApp Web não disponibilizou o seletor de fotos e vídeos.")

    # O WhatsApp mantém vários inputs de arquivo no DOM. Prefere o input cujo
    # accept corresponde ao tipo de mídia da pasta.
    def aceita_midia(elemento):
        accept = (elemento.get_attribute("accept") or "").lower()
        if tem_video and not tem_imagem:
            return "video" in accept
        return "image" in accept

    candidatos = [
        elemento for elemento in file_inputs if aceita_midia(elemento)
    ]
    file_input = (candidatos or file_inputs)[-1]

    if len(midias) > 1 and not file_input.get_attribute("multiple"):
        # Algumas versões do WhatsApp recriam o input de fotos sem o atributo
        # multiple. Ativa-o neste input antes de enviar os caminhos ao Selenium.
        driver.execute_script(
            "arguments[0].multiple = true; arguments[0].setAttribute('multiple', '');",
            file_input,
        )

    # A mesma pasta pode ser enviada mais de uma vez. Limpar o valor anterior
    # força o WhatsApp a processar novamente a seleção dos mesmos caminhos.
    driver.execute_script("arguments[0].value = '';", file_input)
    file_input.send_keys("\n".join(midias))
    time.sleep(TEMPO_PREVIEW_VIDEO if tem_video else TEMPO_PREVIEW)

    def localizar_botao_enviar(navegador):
        seletores = (
            "//*[@role='dialog' or @aria-modal='true']//div[@role='button' and starts-with(@aria-label, 'Enviar')]",
            "//div[@role='button' and starts-with(@aria-label, 'Enviar')]",
        )
        for seletor in seletores:
            botoes = [
                elemento for elemento in navegador.find_elements(By.XPATH, seletor)
                if elemento.is_displayed() and elemento.is_enabled()
            ]
            if botoes:
                return botoes[-1]
        return False
    send_btn = WebDriverWait(driver, TEMPO_ESPERA).until(localizar_botao_enviar)

    send_btn.click()
    try:
        WebDriverWait(driver, TEMPO_ENVIO + TEMPO_ESPERA).until(
            EC.invisibility_of_element(send_btn)
        )
    except Exception as exc:
        raise InterromperEnvios(
            "O preview do álbum não fechou após clicar em Enviar. "
            "Interrompi o lote para evitar repetir ou misturar o envio."
        ) from exc
    log_callback("✅ Mídia(s) enviadas com legenda." if legenda else "✅ Mídia(s) enviadas sem legenda.")

    # O ponto é enviado imediatamente depois de cada álbum sem legenda, antes
    # de iniciar o próximo destinatário/pasta.
    if not legenda:
        try:
            try:
                msg_box = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable(
                        (By.XPATH, '//footer//div[@contenteditable="true"]')
                    )
                )
            except Exception:
                msg_box = WebDriverWait(driver, TEMPO_ESPERA).until(
                    EC.element_to_be_clickable(
                        (By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]')
                    )
                )
            msg_box.click()
            time.sleep(0.5)
            msg_box.send_keys(".")
            msg_box.send_keys(Keys.ENTER)
            time.sleep(1)
            log_callback("✅ Ponto separador enviado após a mídia.")
        except Exception as exc:
            log_callback(f"⚠️ Erro ao enviar ponto separador: {exc}")
def iniciar_envio_whatsapp(
    envios_selecionados,
    callback_log=print
):

    global log_callback

    log_callback = callback_log


    for envio in envios_selecionados:
        pasta = envio["pasta"]
        destinatario = envio["destinatario"]

        nome_pasta = envio.get("nome") or os.path.basename(pasta)

        log_callback(
            f"📂 Enviando: {nome_pasta}"
        )

        time.sleep(TEMPO_ENTRE_GRUPOS)
        legenda = None
        midias = _midias_da_pasta(pasta)

        arquivo_texto = next(
            (os.path.join(pasta, arquivo) for arquivo in os.listdir(pasta)
             if arquivo.lower().endswith(".txt")),
            None,
        )
        if arquivo_texto:
            with open(arquivo_texto, "r", encoding="utf-8-sig") as f:
                legenda = f.read().strip()

        if midias:
            if arquivo_texto and legenda:
                log_callback(f"📝 Arquivo TXT da pasta {nome_pasta} será enviado como legenda da mídia.")
            elif arquivo_texto:
                log_callback(f"ℹ️ Arquivo TXT da pasta {nome_pasta} está vazio; será enviado o ponto separador.")
            else:
                log_callback(f"ℹ️ Pasta {nome_pasta} sem TXT; será enviado o ponto separador após a mídia.")
        elif legenda:
            log_callback(f"📝 Mensagem de texto de {nome_pasta} será enviada sem mídias.")
        else:
            log_callback(f"⚠️ {nome_pasta} sem fotos, vídeos ou texto; nada a enviar.")
            continue

        tipo = destinatario.get("tipo", "grupo")
        valor = destinatario.get("valor", "")
        nome_destinatario = str(destinatario.get("nome") or "").strip()
        identificador = nome_destinatario or valor
        identificacao = f"{tipo}: {identificador}"
        tentativa = 0
        enviado = False

        while tentativa < MAX_TENTATIVAS and not enviado:

            try:

                tentativa += 1

                log_callback(
                    f"📤 {identificacao} "
                    f"(Tentativa {tentativa}/{MAX_TENTATIVAS})"
                )

                if tipo == "numero":
                    abrir_numero(valor, destinatario.get("nome"))
                else:
                    abrir_grupo(valor)

                if midias:
                    enviar_midia(pasta, legenda)
                else:
                    enviar_texto(legenda)

                log_callback(f"✅ Enviado para {identificacao}")
                time.sleep(TEMPO_ENTRE_GRUPOS)
                salvar_log_envio(
                    f"[{time.strftime('%d/%m/%Y %H:%M:%S')}] "
                    f"Destinatário: {identificacao} | Pasta: {nome_pasta}"
                )

                enviado = True

            except Exception as e:
                log_callback(f"⚠️ Erro na tentativa {tentativa}: {e}")

                if isinstance(e, InterromperEnvios):
                    raise

                if tentativa < MAX_TENTATIVAS:
                    log_callback(f"⏳ Aguardando {TEMPO_REENVIO}s para nova tentativa...")
                    time.sleep(TEMPO_REENVIO)
                    log_callback(f"🔄 Tentando novamente {identificacao}...")
                else:
                    log_callback(f"❌ Falha ao enviar para {identificacao}")
                    salvar_log_erro(
                        f"[{time.strftime('%d/%m/%Y %H:%M:%S')}] "
                        f"{identificacao} | Falha após {MAX_TENTATIVAS} tentativas | {str(e)}"
                    )
                    time.sleep(TEMPO_ENTRE_ANUNCIOS)

