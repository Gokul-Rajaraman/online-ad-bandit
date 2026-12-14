from django.core.management.base import BaseCommand

from ads.catalog import load_catalog


class Command(BaseCommand):
    help = "Load the arms and creatives from ads/catalog.json"

    def handle(self, *args, **options):
        n = load_catalog()
        self.stdout.write(f"loaded {n} arms")
