from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "core"

router = DefaultRouter()
router.register("municipios", views.MunicipioViewSet, basename="municipio")
router.register("cnaes", views.CnaeViewSet, basename="cnae")
router.register(
    "estabelecimentos", views.EstabelecimentoViewSet, basename="estabelecimento"
)
router.register("campanhas", views.CampanhaViewSet, basename="campanha")

urlpatterns = [
    path("", views.BuscaView.as_view(), name="busca"),
    path("emails/", views.EmailsView.as_view(), name="emails"),
    path("entrar/", views.EntrarView.as_view(), name="entrar"),
    path("cadastro/", views.CadastroView.as_view(), name="cadastro"),
    path("sair/", views.SairView.as_view(), name="sair"),
    path("auth/google/comecar/", views.google_comecar, name="google-comecar"),
    path("auth/google/retorno/", views.google_retorno, name="google-retorno"),
    path("auth/google/dispositivo/", views.google_dispositivo, name="google-dispositivo"),
    path("auth/google/dispositivo/status/", views.google_dispositivo_status, name="google-dispositivo-status"),
    path("whatsapp/", views.WhatsAppView.as_view(), name="whatsapp"),
    path("whatsapp-web/", views.WhatsAppWebView.as_view(), name="whatsapp-web"),
    path(
        "aplicativos/whatsapp-web/",
        views.WhatsAppWebConversasView.as_view(),
        name="whatsapp-web-conversas",
    ),
    path("aplicativos/gmail/", views.GmailView.as_view(), name="gmail"),
    path("api/gmail/conversas/", views.gmail_conversas, name="gmail-conversas"),
    path("api/gmail/conversa/", views.gmail_conversa, name="gmail-conversa"),
    path("api/gmail/enviar/", views.gmail_enviar, name="gmail-enviar"),
    path("disparos/", views.DisparosView.as_view(), name="disparos"),
    path("grupos-salvos/", views.GruposSalvosView.as_view(), name="grupos-salvos"),
    path("api/templates-disparo/", views.templates_disparo, name="templates-disparo"),
    path("api/configuracao-whatsapp/", views.salvar_configuracao_whatsapp, name="configuracao-whatsapp"),
    path("api/listas-contatos/", views.listas_contatos, name="listas-contatos"),
    path("api/listas-contatos/contatos/", views.adicionar_contato_lista, name="contato-lista-adicionar"),
    path("api/listas-contatos/<int:pk>/", views.detalhe_lista_contatos, name="detalhe-lista-contatos"),
    path("api/listas-emails/", views.listas_emails, name="listas-emails"),
    path("api/listas-emails/<int:pk>/", views.detalhe_lista_emails, name="detalhe-lista-emails"),
    path("api/whatsapp-web/status/", views.whatsapp_web_status, name="whatsapp-web-status"),
    path("api/whatsapp-web/conectar/", views.whatsapp_web_conectar, name="whatsapp-web-conectar"),
    path("api/whatsapp-web/conversas/", views.whatsapp_web_conversas, name="whatsapp-web-conversas-abrir"),
    path("api/whatsapp-web/fechar/", views.whatsapp_web_fechar, name="whatsapp-web-fechar"),
    path("api/whatsapp-web/enviar/", views.whatsapp_web_enviar, name="whatsapp-web-enviar"),
    path("api/whatsapp-web/verificar/", views.whatsapp_web_verificar, name="whatsapp-web-verificar"),
    path("api/", include(router.urls)),
]
