"""
Models espelhando as tabelas criadas por core/importar.py em
core/database/produtores.db.

managed = False: o Django NÃO cria, altera nem apaga essas tabelas;
a estrutura continua sendo controlada pelo importar.py.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q


class Municipio(models.Model):
    id = models.IntegerField(primary_key=True)
    nome = models.TextField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "municipios"
        verbose_name = "Município"
        verbose_name_plural = "Municípios"
        ordering = ["nome"]

    def __str__(self):
        return self.nome or f"Município {self.pk}"


class Cnae(models.Model):
    id = models.IntegerField(primary_key=True)
    nome = models.TextField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "cnaes"
        verbose_name = "CNAE"
        verbose_name_plural = "CNAEs"
        ordering = ["nome"]

    def __str__(self):
        return f"{self.pk} - {self.nome}" if self.nome else str(self.pk)


class Estabelecimento(models.Model):
    cnpj = models.TextField(primary_key=True)
    cnae = models.ForeignKey(
        Cnae,
        on_delete=models.DO_NOTHING,
        db_column="cnae",
        db_constraint=False,
        null=True,
        blank=True,
        related_name="estabelecimentos",
    )
    endereco = models.TextField(null=True, blank=True)
    complemento = models.TextField(null=True, blank=True)
    bairro = models.TextField(null=True, blank=True)
    cep = models.TextField(null=True, blank=True)
    uf = models.TextField(null=True, blank=True)
    cidade = models.ForeignKey(
        Municipio,
        on_delete=models.DO_NOTHING,
        db_column="id_cidade",
        db_constraint=False,
        null=True,
        blank=True,
        related_name="estabelecimentos",
    )
    telefone = models.TextField(null=True, blank=True)
    email = models.TextField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "estabelecimentos"
        verbose_name = "Estabelecimento"
        verbose_name_plural = "Estabelecimentos"

    def __str__(self):
        return self.cnpj


# ======================================================================
# Disparos de WhatsApp
# Estas tabelas SÃO gerenciadas pelo Django (managed = True): ao contrário das
# de cima, são criadas por "python manage.py makemigrations core" + "migrate".
# ======================================================================
class Campanha(models.Model):
    """Uma campanha: um template aprovado da Meta enviado a uma lista de contatos."""

    class Status(models.TextChoices):
        RASCUNHO = "rascunho", "Rascunho"
        EM_ANDAMENTO = "em_andamento", "Em andamento"
        PAUSADA = "pausada", "Pausada"
        CONCLUIDA = "concluida", "Concluída"
        CANCELADA = "cancelada", "Cancelada"

    # dados do destinatário que podem preencher as variáveis {{1}}, {{2}}... do template
    VARIAVEIS_PERMITIDAS = ("nome", "cnpj", "cidade")

    nome = models.CharField(max_length=120)
    template_nome = models.CharField(max_length=512)
    template_idioma = models.CharField(max_length=10, default="pt_BR")
    variaveis = models.JSONField(
        default=list,
        blank=True,
        help_text="Dado usado em cada variável do template, na ordem: {{1}}, {{2}}...",
    )
    valor_padrao = models.CharField(
        max_length=60,
        default="cliente",
        blank=True,
        help_text="Usado quando o contato não tem o dado da variável.",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.RASCUNHO
    )
    motivo_pausa = models.CharField(max_length=500, blank=True)
    # quando alguém confirmou que os contatos autorizaram receber (opt-in)
    optin_confirmado_em = models.DateTimeField(null=True, blank=True)
    criada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="campanhas",
    )
    criada_em = models.DateTimeField(auto_now_add=True)
    iniciada_em = models.DateTimeField(null=True, blank=True)
    concluida_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Campanha"
        verbose_name_plural = "Campanhas"
        ordering = ["-id"]

    def __str__(self):
        return self.nome


class Destinatario(models.Model):
    """Um contato de uma campanha e o resultado do envio para ele."""

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        ENVIANDO = "enviando", "Enviando"
        ENVIADO = "enviado", "Enviado"  # aceito pela Meta (ainda sem confirmação de entrega)
        FALHOU = "falhou", "Falhou"
        IGNORADO = "ignorado", "Ignorado"

    campanha = models.ForeignKey(
        Campanha, on_delete=models.CASCADE, related_name="destinatarios"
    )
    # celular em formato internacional, só dígitos (55 + DDD + 9 dígitos)
    telefone = models.CharField(max_length=20)
    nome = models.CharField(max_length=120, blank=True)
    cnpj = models.CharField(max_length=20, blank=True)
    dados = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDENTE
    )
    tentativas = models.PositiveSmallIntegerField(default=0)
    proxima_tentativa = models.DateTimeField(null=True, blank=True)
    wamid = models.CharField(max_length=200, blank=True)
    erro_codigo = models.IntegerField(null=True, blank=True)
    erro_mensagem = models.CharField(max_length=500, blank=True)
    enviado_em = models.DateTimeField(null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Destinatário"
        verbose_name_plural = "Destinatários"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["campanha", "telefone"],
                name="uniq_destinatario_campanha_telefone",
            )
        ]
        indexes = [
            models.Index(fields=["campanha", "status"]),
            models.Index(fields=["status", "enviado_em"]),
        ]

    def __str__(self):
        return self.telefone


class OptOut(models.Model):
    """Número que pediu para não receber mais mensagens: nunca recebe disparos."""

    telefone = models.CharField(max_length=20, unique=True)
    motivo = models.CharField(max_length=255, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Opt-out"
        verbose_name_plural = "Opt-outs"
        ordering = ["-id"]

    def __str__(self):
        return self.telefone


class WhatsappCheck(models.Model):
    """Resultado da verificação "este telefone tem WhatsApp?" feita no WhatsApp Web."""

    telefone = models.CharField(max_length=20, unique=True)
    tem_whatsapp = models.BooleanField()
    verificado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Verificação de WhatsApp"
        verbose_name_plural = "Verificações de WhatsApp"
        ordering = ["-verificado_em"]

    def __str__(self):
        return self.telefone


class ListaContatos(models.Model):
    """Lista nomeada e reutilizável de destinatários de um usuário."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listas_contatos",
    )
    nome = models.CharField(max_length=120)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lista de contatos"
        verbose_name_plural = "Listas de contatos"
        ordering = ["nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "nome"], name="uniq_lista_contatos_usuario_nome"
            )
        ]

    def __str__(self):
        return self.nome


class ContatoLista(models.Model):
    lista = models.ForeignKey(
        ListaContatos, on_delete=models.CASCADE, related_name="contatos"
    )
    telefone = models.CharField(max_length=20, blank=True)
    nome = models.CharField(max_length=120, blank=True)
    cnpj = models.CharField(max_length=20, blank=True)
    dados = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Contato salvo"
        verbose_name_plural = "Contatos salvos"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["lista", "telefone"],
                condition=~Q(telefone=""),
                name="uniq_contato_lista_telefone",
            )
        ]

    def __str__(self):
        return self.nome or self.telefone


class ListaEmails(models.Model):
    """Lista nomeada de endereços de e-mail reutilizável nos envios."""

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listas_emails",
    )
    nome = models.CharField(max_length=120)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lista de e-mails"
        verbose_name_plural = "Listas de e-mails"
        ordering = ["nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "nome"], name="uniq_lista_emails_usuario_nome"
            )
        ]

    def __str__(self):
        return self.nome


class EmailLista(models.Model):
    lista = models.ForeignKey(
        ListaEmails, on_delete=models.CASCADE, related_name="emails"
    )
    endereco = models.EmailField(max_length=254)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "E-mail da lista"
        verbose_name_plural = "E-mails da lista"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["lista", "endereco"], name="uniq_email_lista_endereco"
            )
        ]

    def __str__(self):
        return self.endereco
