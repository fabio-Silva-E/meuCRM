"""
Regras de negócio dos disparos de WhatsApp: telefones, destinatários, fila e envio.

O envio em si é feito pelo comando "python manage.py disparar", que chama
processar_proximo() em loop. Nada aqui bloqueia as requisições web.
"""
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from . import whatsapp_api
from .models import Campanha, Destinatario, OptOut

MAX_TENTATIVAS = 3


# ----------------------------------------------------------------------
# Telefones
# ----------------------------------------------------------------------
def normalizar_telefone(valor):
    """
    Devolve o celular brasileiro em formato internacional (55 + DDD + 9 dígitos),
    só dígitos, ou None se não for um celular válido (fixos são descartados,
    pois não recebem WhatsApp).
    """
    d = re.sub(r"\D", "", str(valor or "")).lstrip("0")
    if len(d) in (10, 11):
        d = "55" + d
    if not d.startswith("55") or len(d) not in (12, 13):
        return None
    ddd, local = d[2:4], d[4:]
    if int(ddd) < 11:
        return None
    if len(local) == 8:  # celular antigo sem o nono dígito
        if local[0] not in "6789":
            return None  # telefone fixo
        local = "9" + local
    if len(local) != 9 or local[0] != "9":
        return None
    return "55" + ddd + local


def primeiro_celular(texto):
    """Primeiro celular válido de um campo com vários telefones ("a, b / c")."""
    for parte in re.split(r"[,;/]", texto or ""):
        numero = normalizar_telefone(parte)
        if numero:
            return numero
    return None


# ----------------------------------------------------------------------
# Destinatários
# ----------------------------------------------------------------------
def adicionar_contatos(campanha, contatos):
    """
    contatos: iterável de dicts {telefone, nome?, cnpj?, cidade?}.
    Normaliza, descarta inválidos, duplicados e números em opt-out.
    Devolve contagens.
    """
    resumo = {"recebidos": 0, "adicionados": 0, "invalidos": 0, "duplicados": 0, "opt_out": 0}
    candidatos = {}
    for c in contatos:
        resumo["recebidos"] += 1
        numero = normalizar_telefone(c.get("telefone"))
        if not numero:
            resumo["invalidos"] += 1
        elif numero in candidatos:
            resumo["duplicados"] += 1
        else:
            candidatos[numero] = c

    if candidatos:
        numeros = list(candidatos)
        bloqueados = set()
        existentes = set()
        for i in range(0, len(numeros), 500):  # limite de variáveis do SQLite
            lote = numeros[i : i + 500]
            bloqueados.update(
                OptOut.objects.filter(telefone__in=lote).values_list("telefone", flat=True)
            )
            existentes.update(
                campanha.destinatarios.filter(telefone__in=lote).values_list(
                    "telefone", flat=True
                )
            )
        novos = []
        for numero, c in candidatos.items():
            if numero in bloqueados:
                resumo["opt_out"] += 1
            elif numero in existentes:
                resumo["duplicados"] += 1
            else:
                novos.append(
                    Destinatario(
                        campanha=campanha,
                        telefone=numero,
                        nome=(c.get("nome") or "")[:120],
                        cnpj=(c.get("cnpj") or "")[:20],
                        dados={"cidade": c.get("cidade") or ""},
                    )
                )
        Destinatario.objects.bulk_create(novos, batch_size=500, ignore_conflicts=True)
        resumo["adicionados"] = len(novos)
    return resumo


def contatos_de_estabelecimentos(queryset, limite=None):
    """Um contato (primeiro celular) por estabelecimento que tenha celular."""
    for est in queryset.only("cnpj", "telefone", "cidade__nome").iterator(chunk_size=1000):
        numero = primeiro_celular(est.telefone)
        if numero:
            yield {
                "telefone": numero,
                "cnpj": est.cnpj,
                "cidade": est.cidade.nome if est.cidade_id and est.cidade else "",
            }


# ----------------------------------------------------------------------
# Resumo
# ----------------------------------------------------------------------
def resumo_campanha(campanha):
    contagem = {
        r["status"]: r["n"]
        for r in campanha.destinatarios.values("status").annotate(n=Count("id"))
    }
    total = sum(contagem.values())
    return {
        "total": total,
        "pendente": contagem.get(Destinatario.Status.PENDENTE, 0),
        "enviando": contagem.get(Destinatario.Status.ENVIANDO, 0),
        "enviado": contagem.get(Destinatario.Status.ENVIADO, 0),
        "falhou": contagem.get(Destinatario.Status.FALHOU, 0),
        "ignorado": contagem.get(Destinatario.Status.IGNORADO, 0),
    }


def enviados_24h():
    desde = timezone.now() - timedelta(hours=24)
    return Destinatario.objects.filter(
        status=Destinatario.Status.ENVIADO, enviado_em__gte=desde
    ).count()


# ----------------------------------------------------------------------
# Ciclo de vida da campanha
# ----------------------------------------------------------------------
class ErroCampanha(Exception):
    pass


def iniciar(campanha, confirmou_optin):
    if campanha.status not in (Campanha.Status.RASCUNHO, Campanha.Status.PAUSADA):
        raise ErroCampanha("Só campanhas em rascunho ou pausadas podem ser iniciadas.")
    if not whatsapp_api.configurado():
        raise ErroCampanha(
            "Credenciais do WhatsApp ausentes: defina WHATSAPP_ACCESS_TOKEN e "
            "WHATSAPP_PHONE_NUMBER_ID (variáveis de ambiente ou arquivo .env)."
        )
    if not campanha.destinatarios.filter(status=Destinatario.Status.PENDENTE).exists():
        raise ErroCampanha("A campanha não tem destinatários pendentes.")
    if not campanha.optin_confirmado_em:
        if not confirmou_optin:
            raise ErroCampanha(
                "Confirme que os contatos autorizaram receber mensagens (opt-in) "
                "antes de iniciar."
            )
        campanha.optin_confirmado_em = timezone.now()
    campanha.status = Campanha.Status.EM_ANDAMENTO
    campanha.motivo_pausa = ""
    campanha.iniciada_em = campanha.iniciada_em or timezone.now()
    campanha.save()


def pausar(campanha, motivo="Pausada manualmente."):
    if campanha.status != Campanha.Status.EM_ANDAMENTO:
        raise ErroCampanha("Só campanhas em andamento podem ser pausadas.")
    campanha.status = Campanha.Status.PAUSADA
    campanha.motivo_pausa = motivo[:500]
    campanha.save(update_fields=["status", "motivo_pausa"])


def cancelar(campanha):
    if campanha.status in (Campanha.Status.CONCLUIDA, Campanha.Status.CANCELADA):
        raise ErroCampanha("Esta campanha já foi encerrada.")
    with transaction.atomic():
        campanha.destinatarios.filter(
            status__in=[Destinatario.Status.PENDENTE, Destinatario.Status.ENVIANDO]
        ).update(status=Destinatario.Status.IGNORADO, erro_mensagem="Campanha cancelada.")
        campanha.status = Campanha.Status.CANCELADA
        campanha.concluida_em = timezone.now()
        campanha.save(update_fields=["status", "concluida_em"])


def reenviar_falhas(campanha):
    """Volta os que falharam para a fila (não reinicia campanha encerrada)."""
    if campanha.status in (Campanha.Status.CONCLUIDA, Campanha.Status.CANCELADA):
        raise ErroCampanha("Campanha encerrada: crie uma nova com esses contatos.")
    return campanha.destinatarios.filter(status=Destinatario.Status.FALHOU).update(
        status=Destinatario.Status.PENDENTE,
        tentativas=0,
        proxima_tentativa=None,
        erro_codigo=None,
        erro_mensagem="",
    )


# ----------------------------------------------------------------------
# Envio
# ----------------------------------------------------------------------
def _limpar(texto):
    # a Meta recusa quebras de linha, tabulações e 4+ espaços seguidos em variáveis
    return " ".join(str(texto or "").split())[:1000]


def montar_componentes(campanha, dest):
    if not campanha.variaveis:
        return None
    parametros = []
    for campo in campanha.variaveis:
        if campo == "nome":
            valor = dest.nome
        elif campo == "cnpj":
            valor = dest.cnpj
        else:
            valor = (dest.dados or {}).get(campo, "")
        valor = _limpar(valor) or _limpar(campanha.valor_padrao) or "-"
        parametros.append({"type": "text", "text": valor})
    return [{"type": "body", "parameters": parametros}]


def recuperar_interrompidos():
    """Destinatários que ficaram 'enviando' porque o worker caiu no meio do envio."""
    return Destinatario.objects.filter(status=Destinatario.Status.ENVIANDO).update(
        status=Destinatario.Status.FALHOU,
        erro_mensagem="Interrompido durante o envio; confira o resultado antes de reenviar.",
    )


def _reservar_proximo():
    agora = timezone.now()
    base = (
        Destinatario.objects.filter(
            campanha__status=Campanha.Status.EM_ANDAMENTO,
            status=Destinatario.Status.PENDENTE,
        )
        .filter(Q(proxima_tentativa__isnull=True) | Q(proxima_tentativa__lte=agora))
        .select_related("campanha")
        .order_by("campanha_id", "id")
    )
    for _ in range(5):
        dest = base.first()
        if dest is None:
            return None
        if Destinatario.objects.filter(
            pk=dest.pk, status=Destinatario.Status.PENDENTE
        ).update(status=Destinatario.Status.ENVIANDO):
            dest.status = Destinatario.Status.ENVIANDO
            return dest
    return None


def _concluir_se_terminou(campanha):
    if not campanha.destinatarios.filter(
        status__in=[Destinatario.Status.PENDENTE, Destinatario.Status.ENVIANDO]
    ).exists():
        Campanha.objects.filter(
            pk=campanha.pk, status=Campanha.Status.EM_ANDAMENTO
        ).update(status=Campanha.Status.CONCLUIDA, concluida_em=timezone.now())


def processar_proximo():
    """
    Envia UMA mensagem. Devolve um texto descrevendo o que aconteceu:
    'ocioso' (nada a enviar), 'limite_24h', 'enviado', 'falhou', 'ignorado',
    'tentar_depois' (erro transitório) ou 'pausada' (credencial inválida).
    """
    limite = settings.DISPAROS_LIMITE_24H
    if limite and enviados_24h() >= limite:
        return "limite_24h"

    dest = _reservar_proximo()
    if dest is None:
        return "ocioso"
    return _processar_reservado(dest, reagendar=True)


def processar_destinatario(dest, reagendar=False):
    """Envia um destinatário específico, para o envio pontual iniciado pela tela."""
    reservado = Destinatario.objects.filter(
        pk=dest.pk, status=Destinatario.Status.PENDENTE
    ).update(status=Destinatario.Status.ENVIANDO)
    if not reservado:
        return "ocupado"
    dest.status = Destinatario.Status.ENVIANDO
    return _processar_reservado(dest, reagendar=reagendar)


def _processar_reservado(dest, reagendar):
    campanha = dest.campanha

    if OptOut.objects.filter(telefone=dest.telefone).exists():
        Destinatario.objects.filter(pk=dest.pk).update(
            status=Destinatario.Status.IGNORADO, erro_mensagem="Número em opt-out."
        )
        _concluir_se_terminou(campanha)
        return "ignorado"

    try:
        wamid = whatsapp_api.enviar_template(
            dest.telefone,
            campanha.template_nome,
            campanha.template_idioma,
            montar_componentes(campanha, dest),
        )
    except whatsapp_api.WhatsAppError as e:
        return _tratar_erro(dest, campanha, e, reagendar=reagendar)

    Destinatario.objects.filter(pk=dest.pk).update(
        status=Destinatario.Status.ENVIADO,
        wamid=wamid,
        enviado_em=timezone.now(),
        tentativas=dest.tentativas + 1,
        erro_codigo=None,
        erro_mensagem="",
    )
    _concluir_se_terminou(campanha)
    return "enviado"


def _tratar_erro(dest, campanha, erro, reagendar=True):
    tentativas = dest.tentativas + 1
    msg = erro.mensagem[:500]

    if erro.autenticacao:
        # token inválido/expirado: devolve o contato à fila e para a campanha
        Destinatario.objects.filter(pk=dest.pk).update(status=Destinatario.Status.PENDENTE)
        Campanha.objects.filter(pk=campanha.pk).update(
            status=Campanha.Status.PAUSADA,
            motivo_pausa=f"Credencial recusada pela Meta ({erro.codigo}): {msg}"[:500],
        )
        return "pausada"

    if erro.codigo == 131048:  # bloqueio por spam: parar é obrigatório
        Destinatario.objects.filter(pk=dest.pk).update(status=Destinatario.Status.PENDENTE)
        Campanha.objects.filter(pk=campanha.pk).update(
            status=Campanha.Status.PAUSADA,
            motivo_pausa=f"Meta limitou o envio por suspeita de spam: {msg}"[:500],
        )
        return "pausada"

    if reagendar and (erro.transitorio or erro.limite) and tentativas < MAX_TENTATIVAS:
        espera = timedelta(minutes=5 if erro.limite else 2 ** tentativas)
        Destinatario.objects.filter(pk=dest.pk).update(
            status=Destinatario.Status.PENDENTE,
            tentativas=tentativas,
            proxima_tentativa=timezone.now() + espera,
            erro_codigo=erro.codigo,
            erro_mensagem=msg,
        )
        return "tentar_depois"

    Destinatario.objects.filter(pk=dest.pk).update(
        status=Destinatario.Status.FALHOU,
        tentativas=tentativas,
        erro_codigo=erro.codigo,
        erro_mensagem=msg,
    )
    _concluir_se_terminou(campanha)
    return "falhou"
