from django.core.management.base import BaseCommand

from ads import experiments


class Command(BaseCommand):
    help = "Rebuild an experiment's Redis state (counts, paused arms, dismissed sets) from Postgres"

    def add_arguments(self, parser):
        parser.add_argument("experiment", type=int)

    def handle(self, *args, experiment, **options):
        counts = experiments.rebuild(experiment)
        self.stdout.write(f"rebuilt experiment {experiment}: {counts}")
