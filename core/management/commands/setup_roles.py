from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from core.roles import ALL_ROLES


class Command(BaseCommand):
    help = "Create the business role groups. Safe to run more than once."

    def handle(self, *args, **options):
        for name in ALL_ROLES:
            _, created = Group.objects.get_or_create(name=name)
            state = "created" if created else "already exists"
            self.stdout.write(f"{name}: {state}")