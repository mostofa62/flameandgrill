from django.core.management.base import BaseCommand

from notifications.tasks import dispatch_due_deliveries


class Command(BaseCommand):
    help = (
        "Hand every unlinked email delivery whose retry wait has elapsed back to the queue. "
        "Linked deliveries are swept via their Notification (dispatch_notifications)."
    )

    def handle(self, *args, **options):
        count = dispatch_due_deliveries()
        self.stdout.write(
            self.style.SUCCESS(
                f"Handled {count} due email deliver(ies). See Admin -> Email task logs for the run detail."
            )
        )
