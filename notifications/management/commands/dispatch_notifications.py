from django.core.management.base import BaseCommand

from notifications.tasks import dispatch_due_notifications


class Command(BaseCommand):
    help = (
        "Hand every notification whose retry wait has elapsed back to the queue. "
        "With Q_CLUSTER_SYNC=true the sends happen immediately; otherwise a qcluster "
        "worker picks them up."
    )

    def handle(self, *args, **options):
        count = dispatch_due_notifications()
        self.stdout.write(
            self.style.SUCCESS(
                f"Handled {count} due notification(s). See Admin -> Email task logs for the run detail."
            )
        )
