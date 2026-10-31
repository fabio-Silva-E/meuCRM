"""
Pesquisa de contatos (e-mail e telefone) de um CNPJ no site maiscnpj.com.br.

Adaptado do pesquisar_cnpj_maiscnpj.py original (que trabalhava com pastas,
dados.txt e vários workers). Aqui o foco é um único CNPJ por vez, vindo do
banco: a função pesquisar_contatos(cnpj) abre a página do CNPJ, extrai
situação, e-mail e telefones e devolve tudo num dicionário. Quem atualiza o
banco é a view (core/views.py).

O Chrome (undetected_chromedriver) é aberto na primeira pesquisa e fica
aberto, reaproveitado nas próximas. As pesquisas são feitas uma de cada vez.
"""
import atexit
import re
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from django.conf import settings
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

URL_BASE = "https://maiscnpj.com.br/cnpj/"

# perfil persistente do Chrome (cookies etc.) na raiz do projeto
PASTA_PERFIL = Path(settings.BASE_DIR) / "perfil_chrome_cnpj"

# True = Chrome invisível (sem abrir janela). Mude em config/settings.py:
#   PESQUISA_CNPJ_HEADLESS = False
# se o site passar a bloquear as consultas ou você quiser ver o navegador.
HEADLESS = getattr(settings, "PESQUISA_CNPJ_HEADLESS", True)


class ErroPesquisa(Exception):
    """Falha ao consultar o site (mensagem pronta para mostrar ao usuário)."""


_LOCK = threading.Lock()
_driver = None
_versao_chrome = None  # versão principal do Chrome instalado (detectada se preciso)


# ----------------------------------------------------------------------
# Navegador
# ----------------------------------------------------------------------
def _criar_driver():
    try:
        import undetected_chromedriver as uc
    except ImportError as exc:
        raise ErroPesquisa(
            "Biblioteca ausente. Rode: "
            "pip install selenium undetected-chromedriver setuptools"
        ) from exc

    PASTA_PERFIL.mkdir(exist_ok=True)

    def abrir(version_main=None):
        # um ChromeOptions novo a cada tentativa (o uc não aceita reutilizar)
        options = uc.ChromeOptions()
        options.add_argument("--lang=pt-BR")
        if HEADLESS:
            options.add_argument("--window-size=1280,900")
        return uc.Chrome(
            options=options,
            user_data_dir=str(PASTA_PERFIL),
            use_subprocess=True,
            headless=HEADLESS,
            version_main=version_main,
        )

    global _versao_chrome
    try:
        driver = abrir(_versao_chrome)
    except Exception as exc:
        # O uc baixa o chromedriver mais recente, que pode ser mais novo que o
        # Chrome instalado ("This version of ChromeDriver only supports Chrome
        # version 156 / Current browser version is 155..."). Nesse caso, lê a
        # versão do Chrome na mensagem e baixa o driver correspondente.
        m = re.search(r"Current browser version is (\d+)", str(exc))
        if not m:
            raise ErroPesquisa(f"Não foi possível abrir o Chrome: {exc}") from exc
        _versao_chrome = int(m.group(1))
        try:
            driver = abrir(_versao_chrome)
        except Exception as exc2:
            raise ErroPesquisa(f"Não foi possível abrir o Chrome: {exc2}") from exc2

    # evita travar se o site demorar numa consulta específica
    driver.set_page_load_timeout(20)
    return driver


def _obter_driver():
    global _driver
    if _driver is None:
        _driver = _criar_driver()
    return _driver


def _fechar_driver():
    global _driver
    if _driver is not None:
        try:
            _driver.quit()
        except Exception:
            pass
        _driver = None


atexit.register(_fechar_driver)


# ----------------------------------------------------------------------
# Leitura da página (mesma lógica do script original)
# ----------------------------------------------------------------------
def _texto_pagina(driver):
    """Lê o texto inteiro da página de uma só vez via JS."""
    try:
        return driver.execute_script("return document.body.innerText;") or ""
    except Exception:
        return ""


def obter_situacao_cadastral(driver, timeout=3):
    """
    Situação cadastral da EMPRESA PESQUISADA (Ativa/Baixada/Suspensa/...),
    ancorada no rótulo "Situação" para não confundir com as "Outras
    Empresas dos Sócios" listadas mais abaixo na página.
    """
    try:
        WebDriverWait(driver, timeout).until(
            lambda d: "Situa" in _texto_pagina(d)
        )
    except TimeoutException:
        pass

    m = re.search(
        r"Situa[cç][aã]o\s+(Ativa|Baixada|Suspensa|Inapta|Nula|Extinta)",
        _texto_pagina(driver),
        re.IGNORECASE,
    )
    return m.group(1).capitalize() if m else None


def obter_situacao_badge(driver):
    """
    Texto do selo de situação da página, ex.:
    <span class="status-badge inativa">Baixada</span>
    Pega o primeiro selo com texto (o da empresa pesquisada, no topo).
    """
    try:
        for el in driver.find_elements(By.CSS_SELECTOR, "span.status-badge"):
            texto = (el.get_attribute("textContent") or "").strip()
            if texto:
                return texto.capitalize()
    except WebDriverException:
        pass
    return None


def empresa_nao_encontrada(driver, timeout=2):
    try:
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located(
                (By.XPATH, "//*[contains(text(),'não encontrad') or contains(text(),'CNPJ inválido')]")
            )
        )
        return True
    except TimeoutException:
        return False


TERMOS_BLOQUEIO = (
    "limite excedido",
    "muitas requisições",
    "muitas solicitações",
    "tente novamente mais tarde",
    "acesso bloqueado",
)


def _bloqueado(driver):
    texto = _texto_pagina(driver).lower()
    return any(termo in texto for termo in TERMOS_BLOQUEIO)


def _aguardar_liberacao(driver, espera=20, max_tentativas=3):
    """Se o site mostrar tela de bloqueio, recarrega e espera liberar."""
    if not _bloqueado(driver):
        return

    for _ in range(max_tentativas):
        try:
            driver.refresh()
        except WebDriverException:
            pass
        if not _bloqueado(driver):
            return
        time.sleep(espera)

    if _bloqueado(driver):
        raise ErroPesquisa(
            "O site bloqueou temporariamente as consultas. Tente novamente mais tarde."
        )


def extrair_email_site(driver, timeout=3):
    """Compatibilidade: retorna o primeiro e-mail encontrado na página."""
    return next(iter(extrair_emails_site(driver, timeout=timeout)), None)


def _contatos_card_contato(driver):
    """Extrai valores estruturados das linhas do card ``Contato`` do MaisCNPJ."""
    emails = []
    telefones = []
    try:
        cards = driver.find_elements(
            By.XPATH,
            "//div[contains(concat(' ',normalize-space(@class),' '),' card ')]"
            "[.//*[contains(concat(' ',normalize-space(@class),' '),' card-title ') and normalize-space()='Contato']]",
        )
        for card in cards:
            for row in card.find_elements(By.CSS_SELECTOR, ".info-row"):
                try:
                    rotulo = row.find_element(By.CSS_SELECTOR, ".info-label").text.strip().casefold()
                    valor = row.find_element(By.CSS_SELECTOR, ".info-value").text.strip()
                except WebDriverException:
                    continue
                if "email" in rotulo or "e-mail" in rotulo:
                    emails.extend(re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", valor, re.IGNORECASE))
                elif "telefone" in rotulo or "celular" in rotulo or "whatsapp" in rotulo:
                    telefones.append(valor)
    except WebDriverException:
        pass
    return emails, telefones


def extrair_emails_site(driver, timeout=3):
    """Coleta todos os e-mails visíveis e links mailto da página atual."""
    try:
        WebDriverWait(driver, timeout).until(
            lambda d: "@" in _texto_pagina(d) or d.find_elements(By.CSS_SELECTOR, 'a[href^="mailto:"]')
        )
    except TimeoutException:
        pass
    texto = _texto_pagina(driver)
    emails = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", texto, re.IGNORECASE)
    emails_card, _ = _contatos_card_contato(driver)
    emails.extend(emails_card)
    try:
        emails.extend(
            (el.get_attribute("href") or "").split(":", 1)[-1].split("?", 1)[0]
            for el in driver.find_elements(By.CSS_SELECTOR, 'a[href^="mailto:"]')
        )
    except WebDriverException:
        pass
    return list(dict.fromkeys(e.strip().rstrip(".,;:)").lower() for e in emails if "@" in e))


def extrair_telefones_site(driver):
    """
    Telefones da página, só dígitos (DDD + número), na ordem em que
    aparecem e sem repetição — mesmo formato guardado na coluna telefone.
    """
    texto = _texto_pagina(driver)
    padrao = r"(?:\+?55[\s().-]*)?\(?[1-9]\d\)?[\s.-]*9?\d{4}[\s.-]?\d{4}"
    achados = re.findall(padrao, texto)
    _, telefones_card = _contatos_card_contato(driver)
    for valor in telefones_card:
        achados.extend(re.findall(padrao, valor))
    try:
        links = [el.get_attribute("href") or "" for el in driver.find_elements(By.CSS_SELECTOR, 'a[href^="tel:"], a[href*="wa.me/"], a[href*="api.whatsapp.com"]')]
        for link in links:
            nums = re.findall(r"\d{10,13}", link)
            achados.extend(nums)
    except WebDriverException:
        pass
    telefones = []
    for telefone in achados:
        digitos = re.sub(r"\D", "", telefone)
        if len(digitos) in (10, 11, 12, 13) and digitos not in telefones:
            telefones.append(digitos)
    return telefones


def extrair_link_google_maps(driver):
    """Localiza o link da ficha da empresa no Google Maps, quando disponível."""
    try:
        for el in driver.find_elements(By.XPATH, "//a[contains(@href,'google.') and contains(@href,'/maps/')]"):
            href = el.get_attribute("href")
            if href:
                return href
    except WebDriverException:
        pass
    return None


def _url_site_no_maps(driver, url_maps, timeout=12):
    """Abre o Maps e devolve site oficial e contatos exibidos na ficha."""
    resultado = {"site": None, "emails": [], "telefones": []}
    try:
        driver.get(url_maps)
        WebDriverWait(driver, timeout).until(lambda d: bool(_texto_pagina(d)))
        try:
            link = driver.find_element(By.CSS_SELECTOR, 'a[data-item-id="authority"]')
            candidato = link.get_attribute("href") or ""
            if candidato.startswith(("http://", "https://")) and "google." not in urlparse(candidato).netloc:
                resultado["site"] = candidato
        except WebDriverException:
            for link in driver.find_elements(By.XPATH, "//a[contains(@aria-label,'Website') or contains(@aria-label,'Site')]"):
                href = link.get_attribute("href") or ""
                if href.startswith("http") and "google." not in urlparse(href).netloc:
                    resultado["site"] = href
                    break
        resultado["emails"] = extrair_emails_site(driver, timeout=1)
        resultado["telefones"] = extrair_telefones_site(driver)
    except (TimeoutException, WebDriverException):
        pass
    return resultado


def _contatos_do_site_empresa(driver, site, timeout=12):
    """Visita o site do Maps e páginas de contato para coletar e-mails e telefones."""
    contatos = {"emails": [], "telefones": []}
    if not site:
        return contatos
    try:
        driver.get(site)
    except (TimeoutException, WebDriverException):
        try:
            driver.execute_script("window.stop();")
        except WebDriverException:
            return contatos
    paginas = [driver.current_url]
    try:
        links = driver.find_elements(By.CSS_SELECTOR, "a[href]")
        host = urlparse(driver.current_url).netloc.lower()
        for link in links:
            href = link.get_attribute("href") or ""
            texto = (link.text or "").lower()
            alvo = (href + " " + texto).lower()
            if any(p in alvo for p in ("contato", "contact", "fale-conosco", "fale_conosco", "whatsapp", "atendimento")):
                url = urljoin(driver.current_url, href)
                if urlparse(url).scheme in ("http", "https") and urlparse(url).netloc.lower() == host and url not in paginas:
                    paginas.append(url)
            if len(paginas) >= 4:
                break
    except WebDriverException:
        pass
    for url in paginas:
        try:
            if driver.current_url != url:
                driver.get(url)
            WebDriverWait(driver, timeout).until(lambda d: bool(_texto_pagina(d)))
        except TimeoutException:
            try:
                driver.execute_script("window.stop();")
            except WebDriverException:
                continue
        except WebDriverException:
            continue
        contatos["emails"].extend(extrair_emails_site(driver, timeout=1))
        contatos["telefones"].extend(extrair_telefones_site(driver))
    contatos["emails"] = list(dict.fromkeys(contatos["emails"]))
    contatos["telefones"] = list(dict.fromkeys(contatos["telefones"]))
    return contatos


# ----------------------------------------------------------------------
# Pesquisa de um CNPJ
# ----------------------------------------------------------------------
def _consultar(driver, cnpj):
    url = f"{URL_BASE}{cnpj}"

    try:
        driver.get(url)
    except TimeoutException:
        # página lenta: interrompe o carregamento e lê o que já veio
        try:
            driver.execute_script("window.stop();")
        except WebDriverException:
            pass

    _aguardar_liberacao(driver)

    if empresa_nao_encontrada(driver):
        return {
            "cnpj": cnpj,
            "encontrado": False,
            "situacao": None,
            "baixada": False,
            "email": None,
            "emails": [],
            "telefones": [],
            "site": None,
        }

    situacao_texto = obter_situacao_cadastral(driver)
    situacao_selo = obter_situacao_badge(driver)

    # Baixada só se o selo disser "Baixada" E o rótulo "Situação" não
    # contradisser (evita excluir por engano por causa do selo de alguma
    # empresa relacionada listada na página).
    baixada = bool(
        situacao_selo
        and situacao_selo.lower() == "baixada"
        and (situacao_texto is None or situacao_texto.lower() == "baixada")
    )

    resultado = {
        "cnpj": cnpj,
        "encontrado": True,
        "situacao": "Baixada" if baixada else (situacao_texto or situacao_selo),
        "baixada": baixada,
        "email": extrair_email_site(driver),
        "emails": extrair_emails_site(driver),
        "telefones": extrair_telefones_site(driver),
        "site": None,
    }
    url_maps = extrair_link_google_maps(driver)
    if url_maps:
        contatos_maps = _url_site_no_maps(driver, url_maps)
        resultado["site"] = contatos_maps["site"]
        resultado["emails"].extend(contatos_maps["emails"])
        resultado["telefones"].extend(contatos_maps["telefones"])
        contatos_site = _contatos_do_site_empresa(driver, contatos_maps["site"])
        resultado["emails"].extend(contatos_site["emails"])
        resultado["telefones"].extend(contatos_site["telefones"])
        resultado["emails"] = list(dict.fromkeys(e.lower() for e in resultado["emails"]))
        resultado["telefones"] = list(dict.fromkeys(resultado["telefones"]))
        resultado["email"] = resultado["emails"][0] if resultado["emails"] else None
    return resultado


def pesquisar_contatos(cnpj):
    """
    Consulta o CNPJ no maiscnpj.com.br.

    Retorna {"cnpj", "encontrado", "situacao", "baixada", "email", "telefones"}.
    Levanta ErroPesquisa se não for possível consultar.
    """
    cnpj = re.sub(r"\D", "", str(cnpj or ""))
    if len(cnpj) != 14:
        raise ErroPesquisa("CNPJ inválido.")

    with _LOCK:  # o Selenium não é thread-safe: uma pesquisa por vez
        for tentativa in (1, 2):
            try:
                return _consultar(_obter_driver(), cnpj)
            except ErroPesquisa:
                raise
            except WebDriverException as exc:
                # janela fechada / sessão perdida: reabre o Chrome e tenta de novo
                _fechar_driver()
                if tentativa == 2:
                    detalhe = (str(exc).strip().splitlines() or [""])[0]
                    raise ErroPesquisa(f"Falha no navegador: {detalhe}") from exc
