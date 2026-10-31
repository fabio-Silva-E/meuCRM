from django.conf import settings


def admin_habilitado(request):
    """Deixa o template saber se o /admin/ está liberado nesta máquina."""
    return {"admin_habilitado": settings.ADMIN_HABILITADO}


def google_login(request):
    """Conta conectada e acesso padrão, para a barra lateral e as telas de entrada."""
    usuario = getattr(request, "user", None)
    conta = ""
    if usuario is not None and usuario.is_authenticated:
        # O operador automático não é uma conta: é o acesso padrão.
        if not (settings.ACESSO_SEM_LOGIN and usuario.get_username() == settings.USUARIO_PADRAO):
            conta = usuario.email or usuario.get_username()
    return {
        "conta_atual": conta,
        "acesso_padrao": settings.ACESSO_SEM_LOGIN,
    }
