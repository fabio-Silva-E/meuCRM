from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_listacontatos_contatolista_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="contatolista",
            name="telefone",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.RemoveConstraint(
            model_name="contatolista",
            name="uniq_contato_lista_telefone",
        ),
        migrations.AddConstraint(
            model_name="contatolista",
            constraint=models.UniqueConstraint(
                condition=~Q(telefone=""),
                fields=("lista", "telefone"),
                name="uniq_contato_lista_telefone",
            ),
        ),
    ]
