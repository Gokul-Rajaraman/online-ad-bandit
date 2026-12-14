from django.core.management.base import BaseCommand

from ads import experiments


class Command(BaseCommand):
    help = "Start a new experiment and make it active (the previous one is archived)"

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("--kind", choices=["live", "bots"], default="bots")
        parser.add_argument("--scenario", default="default")

    def handle(self, *args, name, kind, scenario, **options):
        exp = experiments.create(name, kind, scenario)
        self.stdout.write(f"experiment {exp.id} ({exp.kind}) is now active")
