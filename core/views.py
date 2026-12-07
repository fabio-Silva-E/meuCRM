import os
import re
import json
import secrets
import shutil
import threading
import time
import uuid
from email.utils import formataddr, parseaddr
from pathlib import Path
from urllib.parse import urlencode

from config import email_config

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.password_validation import validate_password
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.views import View
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes

from . import disparos, email_envio, gmail_web, whatsapp_api
from .models import (
    Campanha,
    Cnae,
    ContatoLista,
    Destinatario,
    EmailLista,
    Estabelecimento,
    ListaContatos,
    ListaEmails,
    Municipio,
)
from .serializers import (
    CampanhaSerializer,
    DestinatarioSerializer,
    CnaeSerializer,
    EstabelecimentoSerializer,
    MunicipioSerializer,
)


# ----------------------------------------------------------------------
# Página de busca (HTML)
# ----------------------------------------------------------------------
class BuscaView(LoginRequiredMixin, TemplateView):
    template_name = "core/busca.html"


class WhatsAppView(LoginRequiredMixin, TemplateView):
    """Tela da integração com o WhatsApp (Meta). Por enquanto só um esqueleto."""

    template_name = "core/whatsapp.html"


class WhatsAppWebView(LoginRequiredMixin, TemplateView):
    """Interface local do envio de fotos pelo WhatsApp Web/Selenium."""

    template_name = "core/whatsapp_web.html"


class WhatsAppWebConversasView(LoginRequiredMixin, TemplateView):
    """Tela de conversas: abre o WhatsApp Web na janela do aplicativo."""

    template_name = "core/whatsapp_web_conversas.html"


class GruposSalvosView(LoginRequiredMixin, TemplateView):
    """Lista os grupos reutilizáveis criados nos sistemas de envio."""

    template_name = "core/grupos_salvos.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto["grupos_contatos"] = (
            ListaContatos.objects.filter(usuario=self.request.user)
            .annotate(total=Count("contatos"))
            .order_by("nome")
        )
        contexto["grupos_emails"] = (
            ListaEmails.objects.filter(usuario=self.request.user)
            .annotate(total=Count("emails"))
            .order_by("nome")
        )
        return contexto


class GmailView(LoginRequiredMixin, TemplateView):
    """Caixa de entrada e composição do Gmail dentro do CRM."""

    template_name = "core/gmail.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update({
            "gmail_configurado": email_envio.configurado() and gmail_web.configurado(),
            "conta_email": settings.EMAIL_HOST_USER,
            "remetente": settings.DEFAULT_FROM_EMAIL,
            "remetente_nome": parseaddr(settings.DEFAULT_FROM_EMAIL)[0],
            "servidor_imap": f"{settings.EMAIL_IMAP_HOST}:{settings.EMAIL_IMAP_PORT}",
        })
        return contexto


# ----------------------------------------------------------------------
# Entrada e cadastro (o acesso padrão como operador continua valendo)
# ----------------------------------------------------------------------
def _contexto_google(request):
    from . import google_login

    return {
        "google_configurado": google_login.login_habilitado(),
        "google_dispositivo": google_login.dispositivo_habilitado(),
        "google_navegador": google_login.navegador_disponivel(request),
    }


def _conta_por_email(email):
    Usuario = get_user_model()
    return (
        Usuario.objects.filter(email__iexact=email).order_by("id").first()
        or Usuario.objects.filter(username__iexact=email).order_by("id").first()
    )


class EntrarView(TemplateView):
    """Tela de login: e-mail e senha cadastrados ou conta Google."""

    template_name = "core/entrar.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(_contexto_google(self.request))
        contexto.setdefault("erro", self.request.GET.get("erro", "")[:400])
        contexto.setdefault("erros", [])
        contexto.setdefault("email_digitado", "")
        return contexto

    def post(self, request):
        email = str(request.POST.get("email") or "").strip()
        senha = request.POST.get("senha") or ""
        erro = ""
        usuario = None

        if not email or not senha:
            erro = "Informe o e-mail e a senha."
        else:
            usuario = authenticate(request, username=email, password=senha)
            if usuario is None:
                conta = _conta_por_email(email)
                if conta is not None:
                    usuario = authenticate(
                        request, username=conta.get_username(), password=senha
                    )
            if usuario is None:
                conta = _conta_por_email(email)
                if conta is not None and not conta.has_usable_password():
                    erro = "Esta conta entra com o Google. Use o botão do Google."
                else:
                    erro = "E-mail ou senha incorretos."
            elif not usuario.is_active:
                erro = "Esta conta está desativada."

        if erro:
            return self.render_to_response(
                self.get_context_data(erro=erro, email_digitado=email)
            )

        login(request, usuario, backend="django.contrib.auth.backends.ModelBackend")
        request.session.pop("google_email", None)
        return redirect("core:busca")


class CadastroView(TemplateView):
    """Cria uma conta com nome, e-mail e senha; o Google é um atalho."""

    template_name = "core/cadastro.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(_contexto_google(self.request))
        contexto.setdefault("erros", [])
        contexto.setdefault("valores", {"nome": "", "email": ""})
        return contexto

    def post(self, request):
        nome = " ".join(str(request.POST.get("nome") or "").split())[:150]
        email = str(request.POST.get("email") or "").strip().lower()
        senha = request.POST.get("senha") or ""
        confirmacao = request.POST.get("confirmacao") or ""
        erros = []

        if not nome:
            erros.append("Informe seu nome.")
        if not email:
            erros.append("Informe o e-mail.")
        else:
            try:
                validate_email(email)
            except ValidationError:
                erros.append("Informe um e-mail válido.")
        if not senha:
            erros.append("Escolha uma senha.")
        elif senha != confirmacao:
            erros.append("As senhas não conferem.")

        if not erros and _conta_por_email(email) is not None:
            erros.append("Já existe uma conta com este e-mail. Use a tela de entrada.")

        partes = nome.split(" ", 1)
        usuario = get_user_model()(
            username=email,
            email=email,
            first_name=partes[0][:150],
            last_name=(partes[1] if len(partes) > 1 else "")[:150],
        )
        if not erros:
            try:
                validate_password(senha, usuario)
            except ValidationError as exc:
                erros.extend(exc.messages)

        if erros:
            return self.render_to_response(
                self.get_context_data(erros=erros, valores={"nome": nome, "email": email})
            )

        usuario.set_password(senha)
        try:
            usuario.save()
        except IntegrityError:
            return self.render_to_response(self.get_context_data(
                erros=["Já existe uma conta com este e-mail. Use a tela de entrada."],
                valores={"nome": nome, "email": email},
            ))

        login(request, usuario, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("core:busca")


class SairView(View):
    """Encerra a conta atual; o acesso padrão volta na próxima página."""

    def get(self, request):
        return redirect("core:entrar")

    def post(self, request):
        logout(request)
        return redirect("core:entrar")


# ----------------------------------------------------------------------
# Elaboração e envio de e-mails (destinatários marcados na Busca)
# ----------------------------------------------------------------------
def _contagem(valor):
    try:
        return max(0, int(valor))
    except (TypeError, ValueError):
        return 0


def _emails_unicos(lista):
    vistos = set()
    unicos = []
    for item in lista:
        email = str(item or "").strip()
        if not email:
            continue
        try:
            validate_email(email)
        except ValidationError:
            continue
        chave = email.lower()
        if chave in vistos:
            continue
        vistos.add(chave)
        unicos.append(email)
    return unicos


def _ler_anexos(arquivos):
    anexos = []
    total = 0
    for arquivo in arquivos:
        limite = settings.EMAIL_MAX_ARQUIVO
        if arquivo.size > limite:
            return [], (
                f"O arquivo “{arquivo.name}” tem {arquivo.size / (1024 * 1024):.1f} MB; "
                f"o limite por arquivo é {limite // (1024 * 1024)} MB."
            )
        total += arquivo.size
        if total > settings.EMAIL_MAX_ANEXOS:
            return [], (
                "Os anexos somam mais de "
                f"{settings.EMAIL_MAX_ANEXOS // (1024 * 1024)} MB. "
                "Envie menos arquivos ou divida em dois e-mails."
            )
        anexos.append((
            arquivo.name,
            arquivo.read(),
            arquivo.content_type or "application/octet-stream",
        ))
    return anexos, ""


def _aplicar_smtp(config):
    """Passa a usar agora a configuração salva, sem reiniciar o programa."""
    settings.EMAIL_HOST = config["host"]
    settings.EMAIL_PORT = config["porta"]
    settings.EMAIL_USE_TLS = config["seguranca"] == "tls"
    settings.EMAIL_USE_SSL = config["seguranca"] == "ssl"
    settings.EMAIL_HOST_USER = config["usuario"]
    settings.EMAIL_HOST_PASSWORD = config["senha"]
    settings.EMAIL_REMETENTE = config["remetente"]
    settings.DEFAULT_FROM_EMAIL = config["remetente"] or config["usuario"]


class EmailsView(LoginRequiredMixin, TemplateView):
    """Tela de elaboração: assunto, mensagem e anexos para os e-mails da Busca."""

    template_name = "core/email.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        destinatarios = self.request.session.get("email_destinatarios", [])
        seguranca = "ssl" if settings.EMAIL_USE_SSL else (
            "tls" if settings.EMAIL_USE_TLS else "nenhuma"
        )
        contexto.update({
            "destinatarios": destinatarios,
            "total": len(destinatarios),
            "email_configurado": email_envio.configurado(),
            "remetente": settings.DEFAULT_FROM_EMAIL,
            "remetente_nome": parseaddr(settings.DEFAULT_FROM_EMAIL)[0],
            "conta_email": parseaddr(settings.DEFAULT_FROM_EMAIL)[1] or settings.EMAIL_HOST_USER,
            "servidor": f"{settings.EMAIL_HOST}:{settings.EMAIL_PORT}",
            "max_arquivo_mb": settings.EMAIL_MAX_ARQUIVO // (1024 * 1024),
            "max_anexos_mb": settings.EMAIL_MAX_ANEXOS // (1024 * 1024),
            "max_destinatarios": settings.EMAIL_MAX_DESTINATARIOS,
            "acima_do_limite": len(destinatarios) > settings.EMAIL_MAX_DESTINATARIOS,
            "listas_email": list(
                ListaEmails.objects.filter(usuario=self.request.user)
                .annotate(total=Count("emails"))
                .order_by("nome")
                .values("id", "nome", "total")
            ),
            "lista_aplicada": "",
            "adicionados": None,
            "ignorados": 0,
            "invalidos": 0,
            "lista_destino_nome": "",
            "smtp": {
                "host": settings.EMAIL_HOST,
                "porta": settings.EMAIL_PORT,
                "seguranca": seguranca,
                "usuario": settings.EMAIL_HOST_USER,
                "remetente": settings.EMAIL_REMETENTE,
                "tem_senha": bool(settings.EMAIL_HOST_PASSWORD),
            },
            "smtp_salvo": self.request.GET.get("smtp") == "salvo",
            "smtp_erro": "",
            "assunto": "",
            "corpo": "",
            "resultados": None,
            "enviados": None,
            "falharam": None,
            "erro": "",
        })
        lista_id = self.request.GET.get("lista")
        if lista_id:
            try:
                contexto["lista_aplicada"] = (
                    ListaEmails.objects.filter(
                        pk=lista_id, usuario=self.request.user
                    ).values_list("nome", flat=True).first()
                    or ""
                )
            except (TypeError, ValueError):
                contexto["lista_aplicada"] = ""

        adicionados = self.request.GET.get("adicionados")
        if adicionados is not None:
            try:
                contexto["adicionados"] = max(0, int(adicionados))
            except (TypeError, ValueError):
                contexto["adicionados"] = 0
            contexto["ignorados"] = _contagem(self.request.GET.get("ignorados"))
            contexto["invalidos"] = _contagem(self.request.GET.get("invalidos"))
            destino_id = self.request.GET.get("lista_destino")
            if destino_id:
                try:
                    contexto["lista_destino_nome"] = (
                        ListaEmails.objects.filter(
                            pk=destino_id, usuario=self.request.user
                        ).values_list("nome", flat=True).first()
                        or ""
                    )
                except (TypeError, ValueError):
                    contexto["lista_destino_nome"] = ""
        return contexto

    def post(self, request, *args, **kwargs):
        acao = request.POST.get("acao", "")
        if acao == "carregar_lista":
            return self._carregar_lista(request)
        if acao == "adicionar_emails":
            return self._adicionar_emails(request)
        if acao == "preparar":
            emails = _emails_unicos(request.POST.getlist("email"))
            if emails:
                request.session["email_destinatarios"] = emails
            else:
                request.session.pop("email_destinatarios", None)
            return redirect("core:emails")
        if acao == "sincronizar":
            emails = _emails_unicos(request.POST.getlist("email"))
            if emails:
                request.session["email_destinatarios"] = emails
            else:
                request.session.pop("email_destinatarios", None)
            return JsonResponse({"total": len(emails)})
        if acao == "limpar":
            request.session.pop("email_destinatarios", None)
            return redirect("core:emails")
        if acao == "salvar_smtp":
            return self._salvar_smtp(request)
        if acao == "salvar_remetente_nome":
            return self._salvar_remetente_nome(request)
        if acao == "enviar":
            return self._enviar(request)
        return redirect("core:emails")

    def _carregar_lista(self, request):
        try:
            lista = ListaEmails.objects.get(
                pk=request.POST.get("lista_id"), usuario=request.user
            )
        except (ListaEmails.DoesNotExist, TypeError, ValueError):
            contexto = self.get_context_data()
            contexto["erro"] = "Lista de e-mails não encontrada."
            return self.render_to_response(contexto)
        emails = _emails_unicos(lista.emails.values_list("endereco", flat=True))
        if emails:
            request.session["email_destinatarios"] = emails
        else:
            request.session.pop("email_destinatarios", None)
        return redirect(f"{reverse('core:emails')}?lista={lista.pk}")

    def _adicionar_emails(self, request):
        """Inclui e-mails digitados na tela nos destinatários do envio."""
        partes = re.split(r"[,;\s]+", request.POST.get("emails", ""))
        validos, invalidos = [], []
        for parte in partes:
            endereco = parte.strip().strip("<>").strip()
            if not endereco:
                continue
            try:
                validate_email(endereco)
            except ValidationError:
                invalidos.append(endereco)
            else:
                validos.append(endereco)

        existentes = _emails_unicos(request.session.get("email_destinatarios", []))
        vistos = {email.lower() for email in existentes}
        novos = []
        for email in validos:
            if email.lower() in vistos:
                continue
            vistos.add(email.lower())
            novos.append(email)

        lista = None
        lista_id = request.POST.get("lista_id")
        if lista_id:
            try:
                lista = ListaEmails.objects.get(pk=lista_id, usuario=request.user)
            except (ListaEmails.DoesNotExist, TypeError, ValueError):
                lista = None

        if novos:
            request.session["email_destinatarios"] = existentes + novos
            if lista is not None:
                na_lista = {
                    endereco.lower()
                    for endereco in lista.emails.values_list("endereco", flat=True)
                }
                criar = [
                    EmailLista(lista=lista, endereco=email)
                    for email in novos
                    if email.lower() not in na_lista
                ]
                if criar:
                    EmailLista.objects.bulk_create(criar)
                    ListaEmails.objects.filter(pk=lista.pk).update(
                        atualizada_em=timezone.now()
                    )

        parametros = {
            "adicionados": len(novos),
            "ignorados": len(validos) - len(novos),
            "invalidos": len(invalidos),
        }
        if lista is not None:
            parametros["lista_destino"] = lista.pk
        return redirect(f"{reverse('core:emails')}?{urlencode(parametros)}")

    def _salvar_smtp(self, request):
        contexto = self.get_context_data()
        host = request.POST.get("smtp_host", "")
        porta = request.POST.get("smtp_porta", "")
        seguranca = request.POST.get("smtp_seguranca", "")
        usuario = request.POST.get("smtp_usuario", "")
        remetente = request.POST.get("smtp_remetente", "")
        contexto["smtp"].update({
            "host": host,
            "porta": porta,
            "seguranca": seguranca,
            "usuario": usuario,
            "remetente": remetente,
        })

        config, erro = email_config.validar(
            host=host,
            porta=porta,
            seguranca=seguranca,
            usuario=usuario,
            senha=request.POST.get("smtp_senha", ""),
            remetente=remetente,
            senha_atual=settings.EMAIL_HOST_PASSWORD,
        )
        if not erro and config["remetente"]:
            _, endereco = parseaddr(config["remetente"])
            try:
                validate_email(endereco)
            except ValidationError:
                erro = "Informe o remetente como Nome <email> ou apenas o e-mail."
        if erro:
            contexto["smtp_erro"] = erro
            return self.render_to_response(contexto)

        try:
            email_config.salvar(config)
        except OSError as exc:
            contexto["smtp_erro"] = f"Não foi possível salvar a configuração: {exc}"
            return self.render_to_response(contexto)

        _aplicar_smtp(config)
        return redirect(f"{reverse('core:emails')}?smtp=salvo")

    def _enviar(self, request):
        contexto = self.get_context_data()
        destinatarios = contexto["destinatarios"]
        assunto = (request.POST.get("assunto") or "").strip()
        corpo = (request.POST.get("corpo") or "").strip()
        nome = re.sub(r"\s+", " ", request.POST.get("remetente_nome") or "").strip()
        contexto["assunto"] = assunto[:300]
        contexto["corpo"] = corpo
        contexto["remetente_nome"] = nome[:120]

        erro = ""
        anexos = []
        if not destinatarios:
            erro = "Nenhum destinatário selecionado. Volte à Busca e marque os e-mails."
        elif not email_envio.configurado():
            erro = (
                "O envio ainda não está configurado. Preencha os dados do SMTP "
                "na tela E-mail e salve."
            )
        elif len(destinatarios) > settings.EMAIL_MAX_DESTINATARIOS:
            erro = (
                f"Selecione no máximo {settings.EMAIL_MAX_DESTINATARIOS} destinatários "
                "por envio."
            )
        elif len(nome) > 120:
            erro = "O nome do remetente deve ter até 120 caracteres."
        elif not assunto:
            erro = "Informe o assunto."
        elif len(assunto) > 300 or "\n" in assunto or "\r" in assunto:
            erro = "O assunto deve ter até 300 caracteres e não pode ter quebras de linha."
        elif not corpo:
            erro = "Escreva a mensagem."
        else:
            anexos, erro = _ler_anexos(request.FILES.getlist("anexos"))

        if erro:
            contexto["erro"] = erro
            return self.render_to_response(contexto)

        remetente = self._lembrar_remetente(nome)
        contexto["remetente"] = settings.DEFAULT_FROM_EMAIL
        try:
            resultados = email_envio.enviar(
                destinatarios, assunto, corpo, anexos, remetente=remetente
            )
        except email_envio.ErroEmail as exc:
            contexto["erro"] = str(exc)
            return self.render_to_response(contexto)

        enviados = [item for item in resultados if item["ok"]]
        falharam = [item for item in resultados if not item["ok"]]
        if falharam:
            request.session["email_destinatarios"] = [item["email"] for item in falharam]
        else:
            request.session.pop("email_destinatarios", None)

        restantes = request.session.get("email_destinatarios", [])
        contexto.update({
            "resultados": resultados,
            "enviados": len(enviados),
            "falharam": len(falharam),
            "destinatarios": restantes,
            "total": len(restantes),
        })
        return self.render_to_response(contexto)

    def _salvar_remetente_nome(self, request):
        """Aplica o nome do remetente sem exigir um envio."""
        nome = re.sub(r"\s+", " ", request.POST.get("remetente_nome") or "").strip()
        if len(nome) > 120:
            return JsonResponse(
                {"detail": "O nome do remetente deve ter até 120 caracteres."}, status=400
            )
        _, endereco = parseaddr(settings.DEFAULT_FROM_EMAIL)
        endereco = endereco or settings.EMAIL_HOST_USER
        if not endereco:
            return JsonResponse(
                {"detail": "Configure o servidor e o usuário do SMTP antes de salvar o nome."},
                status=400,
            )
        self._lembrar_remetente(nome)
        return JsonResponse({
            "ok": True,
            "nome": nome,
            "remetente": settings.DEFAULT_FROM_EMAIL,
        })

    def _lembrar_remetente(self, nome):
        """Monta o From com o nome digitado e guarda para os próximos envios."""
        _, endereco = parseaddr(settings.DEFAULT_FROM_EMAIL)
        endereco = endereco or settings.EMAIL_HOST_USER
        if not nome:
            settings.DEFAULT_FROM_EMAIL = endereco
            settings.EMAIL_REMETENTE = ""
            self._salvar_remetente_config("")
            return endereco

        bruto = f"{nome} <{endereco}>"
        settings.DEFAULT_FROM_EMAIL = bruto
        settings.EMAIL_REMETENTE = bruto
        self._salvar_remetente_config(bruto)
        return formataddr((nome, endereco))

    @staticmethod
    def _salvar_remetente_config(valor):
        config = email_config.carregar()
        if not config.get("usuario"):
            return
        config["remetente"] = valor
        try:
            email_config.salvar(config)
        except OSError:
            pass


def _voltar_para_entrar(mensagem):
    return redirect(f"{reverse('core:entrar')}?{urlencode({'erro': mensagem})}")


@require_POST
def google_comecar(request):
    from . import google_login

    if not google_login.navegador_disponivel(request):
        return _voltar_para_entrar(
            "O login pelo navegador só funciona no endereço de retorno cadastrado "
            "no Google Cloud. Use o código do aplicativo."
        )
    estado = google_login.novo_estado(request)
    return redirect(google_login.url_autorizacao(google_login.uri_de_retorno(request), estado))


def google_retorno(request):
    from . import google_login

    motivo = request.GET.get("error")
    if motivo:
        if motivo == "access_denied":
            return _voltar_para_entrar("Você cancelou a entrada com o Google.")
        return _voltar_para_entrar(f"O Google recusou o acesso ({motivo}).")

    estado = request.GET.get("state", "")
    esperado = request.session.pop("google_estado", "")
    if not estado or not esperado or not secrets.compare_digest(estado, esperado):
        return _voltar_para_entrar("A entrada expirou. Comece de novo.")

    codigo = request.GET.get("code", "")
    if not codigo:
        return _voltar_para_entrar("O Google não devolveu o código de acesso.")
    try:
        dados = google_login.trocar_codigo(codigo, google_login.uri_de_retorno(request))
        google_login.entrar(request, dados)
    except google_login.ErroGoogle as exc:
        return _voltar_para_entrar(str(exc))
    return redirect("core:busca")


@api_view(["POST"])
@permission_classes([AllowAny])
def google_dispositivo(request):
    """Pede ao Google um código para o usuário digitar no navegador."""
    from . import google_login

    if not google_login.dispositivo_habilitado():
        return Response(
            {"detail": "O login pelo aplicativo não está configurado neste computador."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    try:
        dados = google_login.iniciar_dispositivo()
    except google_login.ErroGoogle as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

    request.session["google_device_code"] = dados["device_code"]
    request.session["google_device_expira"] = time.time() + dados["expira_em"]
    return Response({
        "codigo": dados["codigo"],
        "endereco": dados["endereco"],
        "expira_em": dados["expira_em"],
        "intervalo": dados["intervalo"],
    })


@api_view(["GET"])
@permission_classes([AllowAny])
def google_dispositivo_status(request):
    """Consulta se o usuário já aprovou o código; ao aprovar, entra na conta."""
    from . import google_login

    codigo = request.session.get("google_device_code")
    if not codigo:
        return Response({"situacao": "sem_codigo", "detail": "Gere um novo código."})
    if time.time() > (request.session.get("google_device_expira") or 0):
        request.session.pop("google_device_code", None)
        request.session.pop("google_device_expira", None)
        return Response({"situacao": "expirado", "detail": "O código expirou. Gere um novo."})

    try:
        resultado = google_login.consultar_dispositivo(codigo)
    except google_login.ErroGoogle as exc:
        return Response(
            {"situacao": "erro", "detail": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    if resultado["situacao"] != "concluido":
        return Response(resultado)

    try:
        google_login.entrar(request, resultado["dados"])
    except google_login.ErroGoogle as exc:
        return Response({"situacao": "recusado", "detail": str(exc)})
    finally:
        request.session.pop("google_device_code", None)
        request.session.pop("google_device_expira", None)
    return Response({"situacao": "concluido", "email": resultado["dados"]["email"]})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def whatsapp_web_status(request):
    from . import whatsapp_web_service

    return Response(whatsapp_web_service.estado())


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def whatsapp_web_conectar(request):
    from . import whatsapp_web_service

    sucesso, mensagem = whatsapp_web_service.conectar()
    status_code = status.HTTP_200_OK if sucesso else status.HTTP_503_SERVICE_UNAVAILABLE
    return Response({"detail": mensagem, **whatsapp_web_service.estado()}, status=status_code)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def whatsapp_web_conversas(request):
    from . import whatsapp_web_service

    sucesso, mensagem = whatsapp_web_service.abrir_conversas()
    status_code = status.HTTP_200_OK if sucesso else status.HTTP_503_SERVICE_UNAVAILABLE
    return Response({"detail": mensagem, **whatsapp_web_service.estado()}, status=status_code)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def whatsapp_web_fechar(request):
    from . import whatsapp_web_service

    sucesso, mensagem = whatsapp_web_service.fechar()
    status_code = status.HTTP_200_OK if sucesso else status.HTTP_409_CONFLICT
    return Response({"detail": mensagem, **whatsapp_web_service.estado()}, status=status_code)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def whatsapp_web_enviar(request):
    from . import whatsapp_web_service

    raw_envios = request.data.get("envios")
    if isinstance(raw_envios, str):
        try:
            raw_envios = json.loads(raw_envios)
        except json.JSONDecodeError:
            return Response({"detail": "A lista de envios está inválida."}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(raw_envios, list) or not raw_envios:
        return Response({"detail": "Adicione ao menos uma pasta de mídias ou uma mensagem de texto."}, status=status.HTTP_400_BAD_REQUEST)
    if len(raw_envios) > 50:
        return Response({"detail": "Adicione no máximo 50 envios (pastas ou mensagens)."}, status=status.HTTP_400_BAD_REQUEST)

    extensoes = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov"}
    extensoes_video = {".mp4", ".mov"}
    raiz = settings.BASE_DIR / "core" / "media" / "whatsapp_nao_oficial" / uuid.uuid4().hex
    envios = []
    tamanho_total = 0
    try:
        raiz.mkdir(parents=True, exist_ok=False)
        ids_vistos = set()
        total_imagens = 0
        total_destinatarios = 0
        for indice, item in enumerate(raw_envios, start=1):
            if not isinstance(item, dict):
                raise ValueError("Cada pasta precisa ter um destinatário válido.")
            pasta_id = str(item.get("id") or "")
            destinatarios_item = item.get("destinatarios")
            if not pasta_id.isdigit() or pasta_id in ids_vistos or not isinstance(destinatarios_item, list) or not destinatarios_item:
                raise ValueError("Os dados de uma das pastas são inválidos.")
            ids_vistos.add(pasta_id)
            if len(destinatarios_item) > 500:
                raise ValueError("Adicione no máximo 500 destinatários por pasta.")
            total_destinatarios += len(destinatarios_item)
            if total_destinatarios > 1000:
                raise ValueError("O envio pode conter no máximo 1.000 destinatários no total.")
            destinatarios = []
            for destinatario in destinatarios_item:
                if not isinstance(destinatario, dict) or destinatario.get("tipo") not in {"grupo", "numero"}:
                    raise ValueError("Cada destinatário deve ser um grupo ou número válido.")
                tipo = destinatario["tipo"]
                valor = str(destinatario.get("valor") or "").strip()
                nome_contato = str(destinatario.get("nome") or "").strip()
                if len(nome_contato) > 120:
                    raise ValueError("O nome do contato deve ter até 120 caracteres.")
                if tipo == "grupo":
                    if not valor or len(valor) > 200:
                        raise ValueError("Informe nomes de grupo com até 200 caracteres.")
                else:
                    valor = re.sub(r"\D", "", valor)
                    if valor and not 10 <= len(valor) <= 15:
                        raise ValueError("Use o telefone internacional com DDI, por exemplo 5511999999999.")
                    if not valor and not nome_contato:
                        raise ValueError("Informe o nome salvo no WhatsApp ou um telefone válido.")
                destinatarios.append({"tipo": tipo, "valor": valor, "nome": nome_contato})

            imagens = request.FILES.getlist(f"imagens_{pasta_id}")
            texto = str(item.get("texto") or "").strip()
            if len(texto) > 10000:
                raise ValueError("A mensagem de texto de cada envio deve ter até 10.000 caracteres.")
            if not imagens and not texto:
                raise ValueError(f"O envio {indice} não contém fotos, vídeos nem mensagem de texto.")
            if imagens and texto:
                raise ValueError(f"O envio {indice} deve ter mídias com legenda ou mensagem de texto, não os dois.")
            if len(imagens) > 20:
                raise ValueError("Cada pasta pode conter no máximo 20 arquivos.")
            total_imagens += len(imagens)
            if total_imagens > 200:
                raise ValueError("O envio pode conter no máximo 200 arquivos no total.")
            if any(Path(imagem.name).suffix.lower() not in extensoes for imagem in imagens):
                raise ValueError("Os arquivos devem ser PNG, JPG, JPEG, WEBP, MP4 ou MOV.")
            for imagem in imagens:
                if Path(imagem.name).suffix.lower() in extensoes_video:
                    limite = 64 * 1024 * 1024
                    tipo = "vídeo"
                else:
                    limite = 16 * 1024 * 1024
                    tipo = "foto"
                if imagem.size > limite:
                    raise ValueError(
                        f"O arquivo {imagem.name} passa do limite de "
                        f"{limite // (1024 * 1024)} MB para {tipo}."
                    )
            tamanho_total += sum(imagem.size for imagem in imagens)
            if tamanho_total > 100 * 1024 * 1024:
                raise ValueError("O envio pode ter no máximo 100 MB no total.")

            pasta = raiz / pasta_id
            pasta.mkdir()
            for foto_indice, imagem in enumerate(imagens, start=1):
                nome = f"{foto_indice:02d}{Path(imagem.name).suffix.lower()}"
                with (pasta / nome).open("wb") as destino:
                    for bloco in imagem.chunks():
                        destino.write(bloco)
            if texto:
                (pasta / "mensagem.txt").write_text(texto, encoding="utf-8")
            else:
                legenda = str(item.get("legenda") or "").strip()
                if len(legenda) > 10000:
                    raise ValueError("O arquivo de texto de cada pasta deve ter até 10.000 caracteres.")
                if legenda:
                    (pasta / "legenda.txt").write_text(legenda, encoding="utf-8")
            nome_pasta = str(item.get("nome") or f"Pasta {indice}")[:200]
            for destinatario in destinatarios:
                envios.append({"destinatario": destinatario, "pasta": str(pasta), "nome": nome_pasta})
    except ValueError as exc:
        shutil.rmtree(raiz, ignore_errors=True)
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except OSError as exc:
        shutil.rmtree(raiz, ignore_errors=True)
        return Response({"detail": f"Não foi possível preparar as mídias: {exc}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    sucesso, resultado = whatsapp_web_service.iniciar_envio(envios, str(raiz))
    if not sucesso:
        shutil.rmtree(raiz, ignore_errors=True)
        return Response({"detail": resultado}, status=status.HTTP_409_CONFLICT)
    return Response({"job_id": resultado, "detail": "Envio iniciado.", "status": "enviando"}, status=status.HTTP_202_ACCEPTED)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def whatsapp_web_verificar(request):
    """Diz se um telefone da busca tem WhatsApp, usando a sessão local do WhatsApp Web."""
    from . import whatsapp_web_service

    telefone = str(request.data.get("telefone") or "").strip()
    forcar = str(request.data.get("forcar") or "").strip().lower() in {"1", "true", "sim"}
    try:
        resultado = whatsapp_web_service.verificar_numero(telefone, forcar=forcar)
    except whatsapp_web_service.TelefoneInvalido as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except whatsapp_web_service.WhatsappIndisponivel as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except whatsapp_web_service.ErroVerificacao as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
    return Response(resultado)


class DisparosView(LoginRequiredMixin, TemplateView):
    """Painel de campanhas e estado da fila de disparos."""

    template_name = "core/disparos.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        campanhas = list(Campanha.objects.annotate(
            total_destinatarios=Count("destinatarios")
        ).order_by("-criada_em"))
        for campanha in campanhas:
            campanha.resumo_disparos = disparos.resumo_campanha(campanha)
        context.update({
            "campanhas": campanhas,
            "total_campanhas": len(campanhas),
            "enviados_24h": disparos.enviados_24h(),
            "limite_24h": settings.DISPAROS_LIMITE_24H,
            "intervalo_disparos_ms": int(settings.DISPAROS_INTERVALO_SEGUNDOS * 1000),
            "whatsapp_configurado": whatsapp_api.configurado(),
            "templates_configurados": bool(settings.WHATSAPP_WABA_ID),
        })
        return context


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def templates_disparo(request):
    """Lista templates aprovados na WABA configurada para o painel de disparos."""
    try:
        return Response(whatsapp_api.listar_templates())
    except whatsapp_api.WhatsAppError as exc:
        return Response({"detail": exc.mensagem}, status=status.HTTP_502_BAD_GATEWAY)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def salvar_configuracao_whatsapp(request):
    """Persiste credenciais submetidas na tela de integração no .env local."""
    campos = {
        "token": "WHATSAPP_ACCESS_TOKEN",
        "wabaId": "WHATSAPP_WABA_ID",
        "phoneId": "WHATSAPP_PHONE_NUMBER_ID",
        "graphVersion": "WHATSAPP_GRAPH_VERSION",
    }
    novos = {}
    for campo, chave in campos.items():
        valor = request.data.get(campo)
        if valor is None or not str(valor).strip():
            continue
        valor = str(valor).strip()
        if "\n" in valor or "\r" in valor:
            return Response({"detail": f"Valor inválido para {campo}."}, status=status.HTTP_400_BAD_REQUEST)
        novos[chave] = valor

    if not novos:
        return Response({"detail": "Nenhuma credencial preenchida para salvar."}, status=status.HTTP_400_BAD_REQUEST)

    caminho = settings.BASE_DIR / ".env"
    try:
        linhas = caminho.read_text(encoding="utf-8-sig").splitlines() if caminho.exists() else []
        encontrados = set()
        saida = []
        for linha in linhas:
            chave_existente = linha.partition("=")[0].strip() if "=" in linha else ""
            if chave_existente in novos:
                if chave_existente not in encontrados:
                    saida.append(f"{chave_existente}={novos[chave_existente]}")
                    encontrados.add(chave_existente)
            else:
                saida.append(linha)
        for chave, valor in novos.items():
            if chave not in encontrados:
                saida.append(f"{chave}={valor}")

        temporario = caminho.with_name(caminho.name + ".tmp")
        temporario.write_text("\n".join(saida) + "\n", encoding="utf-8")
        temporario.replace(caminho)
    except OSError as exc:
        return Response(
            {"detail": f"Não foi possível gravar {caminho}: {exc.strerror or exc}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    # Atualiza o processo atual também; o .env serve para os próximos reinícios.
    for chave, valor in novos.items():
        os.environ[chave] = valor
        setattr(settings, chave, valor)
    return Response({"salvas": list(novos.keys()), "arquivo": str(caminho)})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def listas_contatos(request):
    """Lista listas do usuário ou cria/atualiza uma lista reutilizável."""
    if request.method == "GET":
        listas = ListaContatos.objects.filter(usuario=request.user).annotate(
            total=Count("contatos")
        ).values("id", "nome", "total")
        return Response(list(listas))

    nome = str(request.data.get("nome") or "").strip()
    contatos = request.data.get("contatos")
    lista_id = request.data.get("id")
    if not nome:
        return Response({"detail": "Informe um nome para a lista."}, status=status.HTTP_400_BAD_REQUEST)
    if len(nome) > 120:
        return Response({"detail": "O nome da lista deve ter até 120 caracteres."}, status=status.HTTP_400_BAD_REQUEST)
    if not isinstance(contatos, list) or (not contatos and not lista_id):
        return Response({"detail": "Adicione ao menos um contato antes de salvar uma lista nova."}, status=status.HTTP_400_BAD_REQUEST)
    if len(contatos) > 5000:
        return Response({"detail": "O limite é de 5.000 contatos por lista."}, status=status.HTTP_400_BAD_REQUEST)
    if any(not isinstance(contato, dict) for contato in contatos):
        return Response({"detail": "Cada contato deve ser um objeto com telefone e dados opcionais."}, status=status.HTTP_400_BAD_REQUEST)

    normalizados = {}
    invalidos = 0
    duplicados = 0
    for contato in contatos:
        telefone_bruto = str(contato.get("telefone") or "").strip()
        nome_contato = str(contato.get("nome") or "").strip()[:120]
        if telefone_bruto:
            telefone = disparos.normalizar_telefone(telefone_bruto)
            if not telefone:
                invalidos += 1
                continue
            chave = f"telefone:{telefone}"
        elif nome_contato:
            telefone = ""
            chave = f"nome:{nome_contato.casefold()}"
        else:
            invalidos += 1
            continue

        if chave in normalizados:
            duplicados += 1
        else:
            normalizados[chave] = (telefone, contato, nome_contato)
    if not normalizados and contatos:
        return Response({"detail": "A lista precisa ter um nome salvo no WhatsApp ou um telefone válido em cada contato."}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        if lista_id:
            try:
                lista = ListaContatos.objects.get(pk=lista_id, usuario=request.user)
            except (ListaContatos.DoesNotExist, ValueError, TypeError):
                return Response({"detail": "Lista não encontrada."}, status=status.HTTP_404_NOT_FOUND)
            if ListaContatos.objects.filter(usuario=request.user, nome=nome).exclude(pk=lista.pk).exists():
                return Response({"detail": "Você já tem outra lista com esse nome."}, status=status.HTTP_409_CONFLICT)
            lista.nome = nome
            lista.save(update_fields=["nome", "atualizada_em"])
            lista.contatos.all().delete()
        else:
            lista, _ = ListaContatos.objects.get_or_create(usuario=request.user, nome=nome)
            lista.contatos.all().delete()

        ContatoLista.objects.bulk_create([
            ContatoLista(
                lista=lista,
                telefone=telefone,
                nome=nome_contato,
                cnpj=str(contato.get("cnpj") or "")[:20],
                dados={"cidade": str(contato.get("cidade") or "")[:120]},
            )
            for telefone, contato, nome_contato in normalizados.values()
        ], batch_size=500)

    return Response({
        "id": lista.id,
        "nome": lista.nome,
        "total": len(normalizados),
        "invalidos": invalidos,
        "duplicados": duplicados,
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def adicionar_contato_lista(request):
    """
    Acrescenta um telefone já verificado no WhatsApp a uma lista de contatos.

    Recebe lista_id (lista existente) ou nome (cria a lista se não existir),
    sem apagar o que a lista já tem.
    """
    from . import whatsapp_web_service

    try:
        telefone = "55" + whatsapp_web_service.normalizar_telefone(
            request.data.get("telefone")
        )
    except whatsapp_web_service.TelefoneInvalido as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    lista_id = request.data.get("lista_id")
    nome = str(request.data.get("nome") or "").strip()
    if lista_id:
        try:
            lista = ListaContatos.objects.get(pk=lista_id, usuario=request.user)
        except (ListaContatos.DoesNotExist, ValueError, TypeError):
            return Response({"detail": "Lista não encontrada."}, status=status.HTTP_404_NOT_FOUND)
    elif nome:
        if len(nome) > 120:
            return Response(
                {"detail": "O nome da lista deve ter até 120 caracteres."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        lista, _ = ListaContatos.objects.get_or_create(usuario=request.user, nome=nome)
    else:
        return Response(
            {"detail": "Escolha uma lista ou informe o nome de uma nova lista."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    total = lista.contatos.count()
    if total >= 5000 and not lista.contatos.filter(telefone=telefone).exists():
        return Response(
            {"detail": "A lista já tem 5.000 contatos."}, status=status.HTTP_409_CONFLICT
        )

    _, criado = ContatoLista.objects.get_or_create(
        lista=lista,
        telefone=telefone,
        defaults={
            "cnpj": str(request.data.get("cnpj") or "")[:20],
            "dados": {"cidade": str(request.data.get("cidade") or "")[:120]},
        },
    )
    if criado:
        lista.save(update_fields=["atualizada_em"])
    return Response({
        "id": lista.id,
        "nome": lista.nome,
        "total": total + 1 if criado else total,
        "novo": criado,
    })


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def detalhe_lista_contatos(request, pk):
    try:
        lista = ListaContatos.objects.get(pk=pk, usuario=request.user)
    except ListaContatos.DoesNotExist:
        return Response({"detail": "Lista não encontrada."}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "DELETE":
        lista.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    contatos = [{
        "telefone": contato.telefone,
        "nome": contato.nome,
        "cnpj": contato.cnpj,
        "cidade": (contato.dados or {}).get("cidade", ""),
    } for contato in lista.contatos.all()]
    return Response({"id": lista.id, "nome": lista.nome, "contatos": contatos})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def listas_emails(request):
    """Lista, cria ou complementa listas de e-mails do usuário."""
    if request.method == "GET":
        listas = (
            ListaEmails.objects.filter(usuario=request.user)
            .annotate(total=Count("emails"))
            .order_by("nome")
            .values("id", "nome", "total")
        )
        return Response(list(listas))

    lista_id = request.data.get("lista_id")
    nome = str(request.data.get("nome") or "").strip()
    emails = request.data.get("emails")
    if not isinstance(emails, list) or not emails:
        return Response(
            {"detail": "Selecione ao menos um e-mail antes de salvar a lista."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if len(emails) > 5000:
        return Response(
            {"detail": "O limite é de 5.000 e-mails por lista."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    normalizados = []
    vistos = set()
    invalidos = 0
    for item in emails:
        endereco = str(item or "").strip().lower()
        try:
            validate_email(endereco)
        except ValidationError:
            invalidos += 1
            continue
        if endereco not in vistos:
            vistos.add(endereco)
            normalizados.append(endereco)
    if not normalizados:
        return Response(
            {"detail": "Nenhum e-mail válido na seleção."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    with transaction.atomic():
        if lista_id:
            try:
                lista = ListaEmails.objects.get(pk=lista_id, usuario=request.user)
            except (ListaEmails.DoesNotExist, TypeError, ValueError):
                return Response(
                    {"detail": "Lista não encontrada."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            if not nome:
                return Response(
                    {"detail": "Informe um nome para a lista."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if len(nome) > 120:
                return Response(
                    {"detail": "O nome da lista deve ter até 120 caracteres."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if ListaEmails.objects.filter(
                usuario=request.user, nome__iexact=nome
            ).exists():
                return Response(
                    {
                        "detail": (
                            "Você já tem uma lista com esse nome. "
                            "Escolha adicionar à lista existente."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            lista = ListaEmails.objects.create(usuario=request.user, nome=nome)

        existentes = set(lista.emails.values_list("endereco", flat=True))
        novos = [endereco for endereco in normalizados if endereco not in existentes]
        if len(existentes) + len(novos) > 5000:
            return Response(
                {"detail": "A lista já tem 5.000 e-mails."},
                status=status.HTTP_409_CONFLICT,
            )
        if novos:
            EmailLista.objects.bulk_create(
                [EmailLista(lista=lista, endereco=endereco) for endereco in novos],
                batch_size=500,
            )
            lista.save(update_fields=["atualizada_em"])
        total = lista.emails.count()

    return Response({
        "id": lista.id,
        "nome": lista.nome,
        "total": total,
        "novos": len(novos),
        "duplicados": len(normalizados) - len(novos),
        "invalidos": invalidos,
    })


@api_view(["GET", "DELETE"])
@permission_classes([IsAuthenticated])
def detalhe_lista_emails(request, pk):
    try:
        lista = ListaEmails.objects.get(pk=pk, usuario=request.user)
    except ListaEmails.DoesNotExist:
        return Response(
            {"detail": "Lista não encontrada."}, status=status.HTTP_404_NOT_FOUND
        )
    if request.method == "DELETE":
        lista.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    emails = list(lista.emails.values_list("endereco", flat=True))
    return Response({
        "id": lista.id,
        "nome": lista.nome,
        "total": len(emails),
        "emails": emails,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def gmail_conversas(request):
    """Lista os e-mails com quem dá para conversar: listas salvas + quem escreveu."""
    aviso = ""
    mensagens = []
    if gmail_web.configurado():
        try:
            mensagens = gmail_web.listar_mensagens(60)
        except gmail_web.ErroGmail as exc:
            aviso = str(exc)
    else:
        aviso = "Configure o e-mail em E-mails antes de abrir as conversas."

    conversas = {}
    for mensagem in mensagens:
        email = (mensagem.get("email") or "").strip().lower()
        if not email:
            continue
        item = conversas.get(email)
        if item is None:
            item = conversas[email] = {
                "email": email,
                "nome": mensagem.get("remetente") or email,
                "assunto": mensagem.get("assunto") or "",
                "data": mensagem.get("data") or "",
                "data_iso": mensagem.get("data_iso") or "",
                "nao_lidas": 0,
                "lista": "",
            }
        if not mensagem.get("lido"):
            item["nao_lidas"] += 1

    enderecos = (
        EmailLista.objects.filter(lista__usuario=request.user)
        .values_list("endereco", "lista__nome")
        .order_by("endereco")[:500]
    )
    for endereco, nome_lista in enderecos:
        email = (endereco or "").strip().lower()
        if not email:
            continue
        item = conversas.get(email)
        if item is None:
            conversas[email] = {
                "email": email,
                "nome": email,
                "assunto": "",
                "data": "",
                "data_iso": "",
                "nao_lidas": 0,
                "lista": nome_lista or "",
            }
        elif nome_lista and not item["lista"]:
            item["lista"] = nome_lista

    termo = request.query_params.get("q", "").strip().lower()
    lista = list(conversas.values())
    if termo:
        lista = [
            item for item in lista
            if termo in item["email"]
            or termo in item["nome"].lower()
            or termo in item["lista"].lower()
        ]
    com_mensagens = sorted(
        (item for item in lista if item["data_iso"]),
        key=lambda item: item["data_iso"],
        reverse=True,
    )
    sem_mensagens = sorted(
        (item for item in lista if not item["data_iso"]),
        key=lambda item: (item["nome"] or item["email"]).lower(),
    )
    return Response({
        "conversas": (com_mensagens + sem_mensagens)[:500],
        "aviso": aviso,
        "conta": settings.EMAIL_HOST_USER,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def gmail_conversa(request):
    """Abre a conversa com um e-mail: recebidas e enviadas, em ordem."""
    if not gmail_web.configurado():
        return Response(
            {"detail": "Configure o e-mail em E-mails antes de abrir as conversas."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    email = str(request.query_params.get("email") or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return Response(
            {"detail": "Informe um e-mail válido para abrir a conversa."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    desde = {
        "recebida": request.query_params.get("desde_recebida", ""),
        "enviada": request.query_params.get("desde_enviada", ""),
    }
    try:
        mensagens = gmail_web.ler_conversa(email, desde=desde)
    except gmail_web.ErroGmail as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({"email": email, "mensagens": mensagens})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def gmail_enviar(request):
    """Envia uma mensagem escrita na tela Gmail."""
    if not email_envio.configurado():
        return Response(
            {"detail": "Configure o servidor de envio em E-mails antes de mandar mensagens."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    para = request.data.get("para")
    if isinstance(para, str):
        para = re.split(r"[,;\s]+", para)
    if not isinstance(para, list):
        return Response(
            {"detail": "Informe ao menos um destinatário."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    destinatarios = []
    vistos = set()
    invalidos = []
    for item in para:
        endereco = str(item or "").strip().lower()
        if not endereco:
            continue
        try:
            validate_email(endereco)
        except ValidationError:
            invalidos.append(endereco[:120])
            continue
        if endereco not in vistos:
            vistos.add(endereco)
            destinatarios.append(endereco)
    if invalidos:
        return Response(
            {"detail": "Confira os endereços: " + ", ".join(invalidos[:5])},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not destinatarios:
        return Response(
            {"detail": "Informe ao menos um destinatário."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if len(destinatarios) > 20:
        return Response(
            {"detail": "O limite é de 20 destinatários por mensagem."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    assunto = str(request.data.get("assunto") or "").strip()
    corpo = str(request.data.get("corpo") or "").replace("\r\n", "\n").strip()
    if "\n" in assunto or "\r" in assunto:
        return Response(
            {"detail": "O assunto não pode ter quebras de linha."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if len(assunto) > 200:
        return Response(
            {"detail": "O assunto deve ter até 200 caracteres."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not corpo:
        return Response(
            {"detail": "Escreva a mensagem antes de enviar."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if len(corpo) > 50000:
        return Response(
            {"detail": "A mensagem passou do limite de 50.000 caracteres."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        email_envio.enviar_um(destinatarios, assunto or "(sem assunto)", corpo)
    except email_envio.ErroEmail as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({"ok": True, "destinatarios": destinatarios})


class CampanhaViewSet(viewsets.ModelViewSet):
    """API autenticada para administrar campanhas e seus destinatários."""

    queryset = Campanha.objects.all()
    serializer_class = CampanhaSerializer

    @action(detail=True, methods=["get", "post"], url_path="destinatarios")
    def destinatarios(self, request, pk=None):
        campanha = self.get_object()
        if request.method == "POST":
            contatos = request.data.get("contatos")
            if not isinstance(contatos, list):
                return Response(
                    {"detail": "Envie 'contatos' como uma lista."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            resumo = disparos.adicionar_contatos(campanha, contatos)
            return Response(resumo, status=status.HTTP_201_CREATED)
        qs = campanha.destinatarios.order_by("id")
        status_dest = request.query_params.get("status")
        if status_dest in Destinatario.Status.values:
            qs = qs.filter(status=status_dest)
        page = self.paginate_queryset(qs)
        dados = DestinatarioSerializer(page or qs, many=True).data
        return self.get_paginated_response(dados) if page is not None else Response(dados)

    @action(detail=True, methods=["post"], url_path="iniciar")
    def iniciar(self, request, pk=None):
        campanha = self.get_object()
        try:
            disparos.iniciar(campanha, _verdadeiro(request.data.get("confirmou_optin")))
        except disparos.ErroCampanha as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(campanha).data)

    @action(detail=True, methods=["post"], url_path="enviar-teste")
    def enviar_teste(self, request, pk=None):
        """Envia pela requisição web um teste isolado com um único destinatário."""
        campanha = self.get_object()
        if campanha.destinatarios.count() != 1 or not campanha.destinatarios.filter(
            status=Destinatario.Status.PENDENTE
        ).exists():
            return Response(
                {"detail": "O envio de teste exige exatamente um destinatário pendente."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limite = settings.DISPAROS_LIMITE_24H
        if limite and disparos.enviados_24h() >= limite:
            return Response(
                {"detail": "O limite de envios das últimas 24 horas foi atingido."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        try:
            disparos.iniciar(campanha, _verdadeiro(request.data.get("confirmou_optin")))
        except disparos.ErroCampanha as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        destinatario = campanha.destinatarios.get(status=Destinatario.Status.PENDENTE)
        resultado = disparos.processar_destinatario(destinatario)
        destinatario.refresh_from_db()
        campanha.refresh_from_db()
        return Response({
            "resultado": resultado,
            "campanha": self.get_serializer(campanha).data,
            "destinatario": DestinatarioSerializer(destinatario).data,
        })

    @action(detail=True, methods=["post"], url_path="processar-proximo")
    def processar_proximo(self, request, pk=None):
        """Processa um contato por requisição para campanhas iniciadas pela interface."""
        campanha = self.get_object()
        if campanha.status != Campanha.Status.EM_ANDAMENTO:
            return Response({"detail": "A campanha não está em andamento."}, status=status.HTTP_400_BAD_REQUEST)

        limite = settings.DISPAROS_LIMITE_24H
        if limite and disparos.enviados_24h() >= limite:
            return Response({
                "resultado": "limite_24h",
                "resumo": disparos.resumo_campanha(campanha),
            })

        agora = timezone.now()
        destinatario = campanha.destinatarios.filter(
            status=Destinatario.Status.PENDENTE
        ).filter(
            Q(proxima_tentativa__isnull=True) | Q(proxima_tentativa__lte=agora)
        ).order_by("id").first()

        if destinatario:
            resultado = disparos.processar_destinatario(destinatario, reagendar=True)
        elif campanha.destinatarios.filter(status=Destinatario.Status.ENVIANDO).exists():
            resultado = "processando"
        elif campanha.destinatarios.filter(status=Destinatario.Status.PENDENTE).exists():
            resultado = "aguardando_tentativa"
        else:
            resultado = "concluido"
            disparos._concluir_se_terminou(campanha)

        campanha.refresh_from_db()
        if resultado not in ("processando", "aguardando_tentativa", "concluido"):
            campanha.refresh_from_db()
        proxima = campanha.destinatarios.filter(
            status=Destinatario.Status.PENDENTE,
            proxima_tentativa__isnull=False,
        ).order_by("proxima_tentativa").values_list("proxima_tentativa", flat=True).first()
        return Response({
            "resultado": resultado,
            "resumo": disparos.resumo_campanha(campanha),
            "status": campanha.status,
            "motivo_pausa": campanha.motivo_pausa,
            "proxima_tentativa": proxima.isoformat() if proxima else None,
        })

    @action(detail=True, methods=["post"], url_path="pausar")
    def pausar(self, request, pk=None):
        campanha = self.get_object()
        try:
            disparos.pausar(campanha, request.data.get("motivo", "Pausada manualmente."))
        except disparos.ErroCampanha as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(campanha).data)

    @action(detail=True, methods=["post"], url_path="cancelar")
    def cancelar(self, request, pk=None):
        campanha = self.get_object()
        try:
            disparos.cancelar(campanha)
        except disparos.ErroCampanha as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(campanha).data)

    @action(detail=True, methods=["post"], url_path="reenviar-falhas")
    def reenviar_falhas(self, request, pk=None):
        campanha = self.get_object()
        try:
            quantidade = disparos.reenviar_falhas(campanha)
        except disparos.ErroCampanha as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"reenviados": quantidade})


# ----------------------------------------------------------------------
# API (JSON) consumida pela página de busca
# ----------------------------------------------------------------------
class MunicipioViewSet(viewsets.ReadOnlyModelViewSet):
    """Lista completa (sem paginação) para popular o filtro de municípios."""

    queryset = Municipio.objects.order_by("nome")
    serializer_class = MunicipioSerializer
    pagination_class = None


class CnaeViewSet(viewsets.ReadOnlyModelViewSet):
    """Lista completa (sem paginação) para popular o filtro de CNAEs."""

    queryset = Cnae.objects.order_by("nome")
    serializer_class = CnaeSerializer
    pagination_class = None


_VALIDADE_CONTAGEM = 300  # segundos
_contagens = {}
_trava_contagens = threading.Lock()


def _contar_com_cache(queryset):
    """
    COUNT(*) da busca é o que mais pesa: sem filtro ele varre as 73,8 milhões
    de linhas. O total só muda quando o importador acrescenta registros ou a
    pesquisa de CNPJ exclui um, então guardar por cinco minutos evita repetir
    a varredura a cada página navegada.
    """
    chave = str(queryset.query)
    agora = time.monotonic()
    with _trava_contagens:
        salvo = _contagens.get(chave)
        if salvo is not None and agora - salvo[1] < _VALIDADE_CONTAGEM:
            return salvo[0]
    total = queryset.count()
    with _trava_contagens:
        if len(_contagens) > 100:
            _contagens.clear()
        _contagens[chave] = (total, agora)
    return total


class _PaginatorComContagemEmCache(Paginator):
    @cached_property
    def count(self):
        return _contar_com_cache(self.object_list)


class EstabelecimentoPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = "page_size"
    max_page_size = 1000
    django_paginator_class = _PaginatorComContagemEmCache


def _inteiros(valores):
    """Converte uma lista de strings em inteiros, ignorando valores inválidos."""
    resultado = []
    for valor in valores:
        try:
            resultado.append(int(valor))
        except (TypeError, ValueError):
            continue
    return resultado


def _verdadeiro(valor):
    return str(valor).lower() in {"1", "true", "on", "sim", "s"}


def _separar(valor):
    """Divide um campo com vários contatos ("a, b / c") em uma lista."""
    return [p.strip() for p in re.split(r"[,;/]", valor or "") if p.strip()]


def _acrescentar(atual, novos, chave):
    """
    Acrescenta ao campo `atual` os contatos de `novos` que ainda não estão
    nele (comparando pela `chave`). Nunca remove nem troca o que já existe.
    Devolve o novo texto, ou None se não houve nada a acrescentar.
    """
    existentes = _separar(atual)
    vistos = {chave(x) for x in existentes}
    adicionar = []
    for novo in novos:
        k = chave(novo)
        if k and k not in vistos:
            vistos.add(k)
            adicionar.append(novo)
    if not adicionar:
        return None
    return ", ".join(existentes + adicionar)


class EstabelecimentoViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Busca de estabelecimentos.

    Parâmetros de consulta (todos opcionais):
      municipio=<id>        repetível: ?municipio=1&municipio=2
      cnae=<id>             repetível
      somente_telefone=1    só registros com telefone
      somente_email=1       só registros com e-mail
      ordenacao=            municipio | cnae | telefone | email | cnpj
                            (municipio/cnae caem para cnpj enquanto o filtro
                            correspondente não estiver aplicado)
      page, page_size       paginação (page_size máximo: 1000)
    """

    serializer_class = EstabelecimentoSerializer
    pagination_class = EstabelecimentoPagination

    ORDENACOES = {
        "municipio": "cidade__nome",
        "cnae": "cnae__nome",
        "telefone": "telefone",
        "email": "email",
        "cnpj": "cnpj",
    }

    def get_queryset(self):
        params = self.request.query_params
        # municipio/cnae são FKs usadas pelo serializer. prefetch_related busca
        # os nomes em uma consulta só depois de cortar a página; join/select_
        # related forçaria o SQLite a juntar TODAS as linhas puladas pelo OFFSET
        # (na página 700 mil a consulta passava de 8 minutos).
        qs = (
            Estabelecimento.objects
            .prefetch_related("cidade", "cnae")
            .only(
                "cnpj",
                "cidade_id",
                "cidade__nome",
                "cnae_id",
                "cnae__nome",
                "bairro",
                "uf",
                "telefone",
                "email",
            )
        )

        municipios = _inteiros(params.getlist("municipio"))
        if municipios:
            qs = qs.filter(cidade_id__in=municipios)

        cnaes = _inteiros(params.getlist("cnae"))
        if cnaes:
            qs = qs.filter(cnae_id__in=cnaes)

        if _verdadeiro(params.get("somente_telefone", "")):
            qs = qs.exclude(telefone__isnull=True).exclude(telefone="")

        if _verdadeiro(params.get("somente_email", "")):
            qs = qs.exclude(email__isnull=True).exclude(email="")

        campo = self.ORDENACOES.get(params.get("ordenacao"), "cidade__nome")
        # Ordenar pelo nome do município (ou do CNAE) sem o filtro
        # correspondente obriga o SQLite a ordenar os 73,8 milhões de linhas
        # antes de devolver a página, o que leva minutos. Sem esse filtro o
        # CNPJ entrega a mesma navegação em milissegundos, pois usa o índice
        # primário.
        if (campo == "cidade__nome" and not municipios) or (
            campo == "cnae__nome" and not cnaes
        ):
            campo = "cnpj"
        # cnpj como desempate: mantém a paginação estável
        if campo == "cnpj":
            return qs.order_by("cnpj")
        return qs.order_by(campo, "cnpj")

    @action(detail=True, methods=["post"], url_path="pesquisar")
    def pesquisar(self, request, pk=None):
        """
        Consulta o CNPJ no maiscnpj.com.br e no site ligado à ficha do Google
        Maps; acrescenta e-mails e telefones encontrados ao que já está no banco.

        Se o site mostrar a empresa como "Baixada", o registro é EXCLUÍDO
        do banco e a resposta traz excluido=true.

        Nos contatos nada é substituído ou apagado: contatos novos entram depois dos
        existentes (separados por ", ") e os que já constam são ignorados.
        Telefones são comparados só pelos dígitos e e-mails sem diferenciar
        maiúsculas. A pesquisa pode levar alguns segundos.
        """
        # importado aqui para o servidor subir mesmo sem o Selenium instalado
        from .pesquisar_cnpj_maiscnpj import ErroPesquisa, pesquisar_contatos

        estabelecimento = self.get_object()

        try:
            resultado = pesquisar_contatos(estabelecimento.cnpj)
        except ErroPesquisa as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY
            )

        # Empresa baixada: remove o registro do banco
        if resultado["baixada"]:
            cnpj = estabelecimento.cnpj
            estabelecimento.delete()
            _contagens.clear()
            return Response(
                {
                    "encontrado": True,
                    "situacao": "Baixada",
                    "excluido": True,
                    "cnpj": cnpj,
                    "mensagem": "Empresa baixada excluída do banco de dados.",
                }
            )

        campos = []
        adicionados = []

        emails_encontrados = resultado.get("emails") or ([resultado["email"]] if resultado.get("email") else [])
        if emails_encontrados:
            novo = _acrescentar(
                estabelecimento.email,
                emails_encontrados,
                lambda e: e.strip().lower(),
            )
            if novo:
                estabelecimento.email = novo.lower()
                campos.append("email")
                adicionados.append("e-mail")

        if resultado["telefones"]:
            novo = _acrescentar(
                estabelecimento.telefone,
                resultado["telefones"],
                lambda t: re.sub(r"\D", "", t),
            )
            if novo:
                estabelecimento.telefone = novo
                campos.append("telefone")
                adicionados.append("telefone")

        if campos:
            estabelecimento.save(update_fields=campos)

        return Response(
            {
                "encontrado": resultado["encontrado"],
                "situacao": resultado["situacao"],
                "adicionados": adicionados,
                "estabelecimento": self.get_serializer(estabelecimento).data,
            }
        )
