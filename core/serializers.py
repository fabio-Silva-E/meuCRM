from rest_framework import serializers

from . import disparos
from .models import Campanha, Cnae, Destinatario, Estabelecimento, Municipio


class MunicipioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Municipio
        fields = ["id", "nome"]
        read_only_fields = fields


class CnaeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cnae
        fields = ["id", "nome"]
        read_only_fields = fields


class CampanhaSerializer(serializers.ModelSerializer):
    """Campanha de disparos. O status muda só pelas ações (iniciar, pausar, cancelar)."""

    resumo = serializers.SerializerMethodField()
    criada_por_nome = serializers.CharField(
        source="criada_por.username", read_only=True, allow_null=True
    )

    class Meta:
        model = Campanha
        fields = [
            "id",
            "nome",
            "template_nome",
            "template_idioma",
            "variaveis",
            "valor_padrao",
            "status",
            "motivo_pausa",
            "optin_confirmado_em",
            "criada_por_nome",
            "criada_em",
            "iniciada_em",
            "concluida_em",
            "resumo",
        ]
        read_only_fields = [
            "status",
            "motivo_pausa",
            "optin_confirmado_em",
            "criada_em",
            "iniciada_em",
            "concluida_em",
        ]

    def get_resumo(self, campanha):
        return disparos.resumo_campanha(campanha)

    def validate_variaveis(self, valor):
        if not isinstance(valor, list):
            raise serializers.ValidationError("Envie uma lista.")
        invalidas = [v for v in valor if v not in Campanha.VARIAVEIS_PERMITIDAS]
        if invalidas:
            raise serializers.ValidationError(
                f"Variáveis inválidas: {', '.join(map(str, invalidas))}. "
                f"Use: {', '.join(Campanha.VARIAVEIS_PERMITIDAS)}."
            )
        return valor

    def validate_template_nome(self, valor):
        valor = valor.strip()
        if not valor:
            raise serializers.ValidationError("Informe o nome do template aprovado.")
        return valor


class DestinatarioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Destinatario
        fields = [
            "id",
            "telefone",
            "nome",
            "cnpj",
            "status",
            "tentativas",
            "erro_codigo",
            "erro_mensagem",
            "enviado_em",
            "wamid",
        ]
        read_only_fields = fields


class EstabelecimentoSerializer(serializers.ModelSerializer):
    municipio_id = serializers.IntegerField(
        source="cidade_id", read_only=True, allow_null=True
    )
    municipio = serializers.CharField(
        source="cidade.nome", read_only=True, allow_null=True
    )
    cnae_id = serializers.IntegerField(read_only=True, allow_null=True)
    cnae_nome = serializers.CharField(
        source="cnae.nome", read_only=True, allow_null=True
    )

    class Meta:
        model = Estabelecimento
        fields = [
            "cnpj",
            "municipio_id",
            "municipio",
            "cnae_id",
            "cnae_nome",
            "bairro",
            "uf",
            "telefone",
            "email",
        ]
        read_only_fields = fields
