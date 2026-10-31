"""
Worker dos disparos de WhatsApp.

    python manage.py disparar            # fica rodando e envia as campanhas "em andamento"
    python manage.py disparar --uma-vez  # envia o que houver e sai

Deixe UM só processo rodando. Ctrl+C para parar com segurança.
"""
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from core import disparos


class Command(BaseCommand):
    help = "Envia as mensagens das campanhas de WhatsApp em andamento."

    def add_arguments(self, parser):
        parser.add_argument(
            "--uma-vez",
            action="store_true",
            help="Sai quando não houver mais nada a enviar agora.",
        )

    def handle(self, *args, **opts):
        intervalo = settings.DISPAROS_INTERVALO_SEGUNDOS
        interrompidos = disparos.recuperar_interrompidos()
        if interrompidos:
            self.stdout.write(
                self.style.WARNING(
                    f"{interrompidos} envio(s) ficaram interrompidos e foram marcados "
                    "como falha: confira no WhatsApp antes de reenviar."
                )
            )
        self.stdout.write("Worker de disparos ativo. Ctrl+C para parar.")
        try:
            while True:
                resultado = disparos.processar_proximo()
                if resultado in ("enviado", "falhou", "ignorado"):
                    self.stdout.write(resultado)
                    time.sleep(intervalo)
                elif resultado == "tentar_depois":
                    self.stdout.write("erro temporário, nova tentativa mais tarde")
                    time.sleep(intervalo)
                elif resultado == "pausada":
                    self.stdout.write(
                        self.style.ERROR("Campanha pausada: veja o motivo na página Disparos.")
                    )
                    time.sleep(intervalo)
                elif resultado == "limite_24h":
                    if opts["uma_vez"]:
                        self.stdout.write("Limite de 24 h atingido.")
                        break
                    self.stdout.write("Limite de 24 h atingido; aguardando 5 min.")
                    time.sleep(300)
                else:  # ocioso
                    if opts["uma_vez"]:
                        break
                    time.sleep(5)
        except KeyboardInterrupt:
            self.stdout.write("\nWorker encerrado.")
