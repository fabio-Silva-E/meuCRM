# core/whatsapp.py

from selenium import webdriver
import os
import subprocess
import time

driver = None

def iniciar_driver():
    global driver

    if driver:
        try:
            driver.current_url
            return driver
        except Exception:
            # A janela foi fechada manualmente; abre outra no mesmo perfil.
            driver = None

    user_data_dir = os.path.join(os.getcwd(), "selenium_profile")

    options = webdriver.ChromeOptions()
    options.add_argument(f"--user-data-dir={user_data_dir}")
    options.add_argument("--profile-directory=Default")

    driver = webdriver.Chrome(options=options)

    driver.get("https://web.whatsapp.com")

    print("Escaneie QR Code...")
    time.sleep(10)

    return driver


def get_driver():

    return driver


def fechar_driver():
    global driver
    user_data_dir = os.path.abspath(os.path.join(os.getcwd(), "selenium_profile"))

    if driver:
        atual = driver
        driver = None
        try:
            atual.quit()
        except Exception:
            # Ainda tenta encerrar o processo pela pasta de perfil exclusiva.
            pass

    # Uma sessão anterior do Selenium pode ter deixado o Chrome destacado e
    # sem referência Python. Encerra somente processos usando este perfil.
    if os.name == "nt":
        comando = r"""
$ErrorActionPreference = 'Stop'
$perfil = [IO.Path]::GetFullPath($env:WHATSAPP_PROFILE_TO_CLOSE)
$perfilRegex = [regex]::Escape($perfil)
$padrao = '(?i)--user-data-dir=(?:"' + $perfilRegex + '"|' + $perfilRegex + ')(?=\s|$)'
try {
    $processos = Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -match $padrao }
    foreach ($processo in $processos) {
        & taskkill.exe /PID $processo.ProcessId /T /F 2>$null | Out-Null
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""
        ambiente = os.environ.copy()
        ambiente["WHATSAPP_PROFILE_TO_CLOSE"] = user_data_dir
        try:
            resultado = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", comando],
                env=ambiente,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if resultado.returncode:
                raise RuntimeError(resultado.stderr.strip() or "Não foi possível localizar o processo do Chrome.")
        except (OSError, subprocess.TimeoutExpired) as exc:
            # Informa falha na verificação para que a tela não diga que fechou.
            raise RuntimeError(f"Não foi possível verificar o Chrome do WhatsApp Web: {exc}") from exc
