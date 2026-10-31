from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0003_contatolista_nome_sem_telefone"),
    ]

    operations = [
        migrations.CreateModel(
            name="WhatsappCheck",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("telefone", models.CharField(max_length=20, unique=True)),
                ("tem_whatsapp", models.BooleanField()),
                ("verificado_em", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Verificação de WhatsApp",
                "verbose_name_plural": "Verificações de WhatsApp",
                "ordering": ["-verificado_em"],
            },
        ),
    ]
