"""Acesso sem login para o usuário comum; /admin/ restrito ao dono do sistema."""
from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.http import HttpResponseNotFound


class AcessoSemLoginMiddleware:
    """
    - Fora de /admin/: se ninguém estiver logado, entra automaticamente como o
      usuário padrão (sem permissão de staff/superusuário). As listas de
      contatos continuam ligadas a um usuário real.
    - /admin/: só existe quando settings.ADMIN_HABILITADO é verdadeiro (máquina
      do dono). Nas demais, responde 404, como se a página não existisse.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith("/admin/"):
            if not settings.ADMIN_HABILITADO:
                return HttpResponseNotFound()
            return self.get_response(request)

        if settings.ACESSO_SEM_LOGIN and not request.user.is_authenticated:
            usuario, criado = get_user_model().objects.get_or_create(
                username=settings.USUARIO_PADRAO,
                defaults={"is_staff": False, "is_superuser": False},
            )
            if criado:
                usuario.set_unusable_password()
                usuario.save(update_fields=["password"])
            if usuario.is_active and not usuario.is_staff:
                login(
                    request,
                    usuario,
                    backend="django.contrib.auth.backends.ModelBackend",
                )

        return self.get_response(request)
