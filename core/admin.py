from django import forms
from django.contrib import admin

from .models import Campanha, Cnae, Destinatario, Estabelecimento, Municipio, OptOut


@admin.register(Municipio)
class MunicipioAdmin(admin.ModelAdmin):
    list_display = ("id", "nome")
    search_fields = ("nome",)
    ordering = ("nome",)
    list_per_page = 100


@admin.register(Cnae)
class CnaeAdmin(admin.ModelAdmin):
    list_display = ("id", "nome")
    search_fields = ("id", "nome")
    ordering = ("nome",)
    list_per_page = 100


@admin.register(Estabelecimento)
class EstabelecimentoAdmin(admin.ModelAdmin):
    list_display = (
        "cnpj",
        "cidade",
        "cnae",
        "telefone",
        "email",
        "bairro",
        "uf",
    )
    list_select_related = ("cidade", "cnae")
    list_filter = ("uf",)
    # "=" busca exata e "^" começa com: aproveitam melhor os índices
    # numa tabela com milhões de linhas.
    search_fields = ("=cnpj", "^telefone", "^email", "^bairro")
    autocomplete_fields = ("cidade", "cnae")
    list_per_page = 100
    # evita um COUNT(*) extra e lento a cada listagem
    show_full_result_count = False
    ordering = ("cnpj",)


@admin.register(Campanha)
class CampanhaAdmin(admin.ModelAdmin):
    list_display = ("nome", "template_nome", "status", "criada_por", "criada_em", "iniciada_em")
    list_filter = ("status",)
    search_fields = ("nome", "template_nome")
    readonly_fields = ("criada_em", "iniciada_em", "concluida_em", "optin_confirmado_em")


@admin.register(Destinatario)
class DestinatarioAdmin(admin.ModelAdmin):
    list_display = (
        "telefone",
        "nome",
        "campanha",
        "status",
        "tentativas",
        "erro_codigo",
        "enviado_em",
    )
    list_filter = ("status", "campanha")
    search_fields = ("=telefone", "=cnpj", "=wamid")
    raw_id_fields = ("campanha",)
    list_select_related = ("campanha",)
    list_per_page = 100
    show_full_result_count = False


class OptOutForm(forms.ModelForm):
    class Meta:
        model = OptOut
        fields = "__all__"

    def clean_telefone(self):
        # importado aqui para evitar import circular com o módulo de disparos
        from .disparos import normalizar_telefone

        telefone = normalizar_telefone(self.cleaned_data["telefone"])
        if not telefone:
            raise forms.ValidationError("Informe um celular brasileiro válido (DDD + número).")
        return telefone


@admin.register(OptOut)
class OptOutAdmin(admin.ModelAdmin):
    form = OptOutForm
    list_display = ("telefone", "motivo", "criado_em")
    search_fields = ("=telefone",)
