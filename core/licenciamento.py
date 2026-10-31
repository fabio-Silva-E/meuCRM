"""Ativação local do FabioConnect CRM usando o formato do gerador existente."""
from __future__ import annotations

import hashlib
import hmac
import platform
import uuid
from datetime import date, datetime

# Mantém compatibilidade com as licenças emitidas pelo gerador enviado pelo
# proprietário do sistema. Para distribuição comercial, migre para assinatura
# assimétrica: uma chave HMAC dentro do cliente pode ser extraída do executável.
SEGREDO_LICENCA = "081118c02c46cb775bf621d6ad8f8f0d916753abc50326aaa354e97b80d8e2c7"


def obter_machine_id() -> str:
    """Gera um identificador estável para vincular uma licença a este computador."""
    identificador = f"{platform.node().strip().casefold()}|{uuid.getnode():012x}|{platform.system()}"
    return hashlib.sha256(identificador.encode("utf-8")).hexdigest()[:32]


def validar_licenca(licenca: str, machine_id: str | None = None) -> tuple[bool, str]:
    """Valida assinatura HMAC, vínculo ao computador e data de expiração."""
    partes = (licenca or "").strip().split("|")
    if len(partes) != 3:
        return False, "Formato de licença inválido."

    id_licenca, expiracao, assinatura = partes
    id_atual = machine_id or obter_machine_id()
    if not hmac.compare_digest(id_licenca, id_atual):
        return False, "Esta licença pertence a outro computador."

    try:
        data_expiracao = datetime.strptime(expiracao, "%Y-%m-%d").date()
    except ValueError:
        return False, "A data de expiração da licença é inválida."

    dados = f"{id_licenca}|{expiracao}"
    assinatura_esperada = hmac.new(
        SEGREDO_LICENCA.encode("utf-8"), dados.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(assinatura, assinatura_esperada):
        return False, "A assinatura da licença não é válida."
    if date.today() > data_expiracao:
        return False, f"A licença expirou em {data_expiracao:%d/%m/%Y}."
    return True, f"Licença válida até {data_expiracao:%d/%m/%Y}."
