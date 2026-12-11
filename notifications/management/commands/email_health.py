from django.core.management.base import BaseCommand

from notifications.health import q_cluster_health
from notifications.models import EmailSetting, ProviderConfig


class Command(BaseCommand):
    help = (
        "Print email provider configuration, quota usage and Django-Q health. "
        "Reads state only; never sends mail and never prints credentials."
    )

    def add_arguments(self, parser):
        parser.add_argument("--test", action="store_true", help="Also ping each enabled provider (network).")

    def handle(self, *args, **options):
        setting = EmailSetting.get_solo()
        self.stdout.write(f"Strategy: {setting.get_strategy_display()} (fallback={setting.fallback_enabled})")
        for provider in ProviderConfig.objects.all():
            remaining = provider.remaining(setting.quota_timezone)
            valid, message = provider.validate_configuration()
            self.stdout.write(
                f"- {provider.kind}: enabled={provider.enabled} valid={valid} "
                f"health={provider.health_status} priority={provider.priority} "
                f"daily_left={remaining.get('daily')} monthly_left={remaining.get('monthly')}"
                + (f" ({message})" if not valid else "")
            )
            if options["test"] and provider.enabled:
                from notifications.email_providers import get_provider

                ok, message = get_provider(provider).test_connection()
                self.stdout.write(f"    test: {'OK' if ok else 'FAIL'} {message}")
        health = q_cluster_health()
        self.stdout.write(self.style.SUCCESS("Queue health:"))
        for key, value in health.items():
            self.stdout.write(f"  {key}: {value}")
