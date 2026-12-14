import logging

from django.core.management.base import BaseCommand

from ads.worker import Worker


class Command(BaseCommand):
    help = "Run the worker: attribute clicks, close windows, update posteriors, run the guardrail"

    def handle(self, *args, **options):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        Worker().run_forever()
