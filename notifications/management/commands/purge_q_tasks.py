from django.conf import settings
from django.core.management.base import BaseCommand

from notifications.maintenance import purge_finished_tasks


class Command(BaseCommand):
    help = (
        "Delete Django-Q's finished-task log rows older than the retention windows. The periodic "
        "cleanup schedule runs this automatically when qcluster is up; use this command for a "
        "manual cleanup or when Q_CLUSTER_SYNC=true leaves the scheduler off."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--success-hours",
            type=int,
            default=None,
            help=(
                "How many hours of successful tasks to keep. Defaults to "
                "Q_TASK_SUCCESS_RETENTION_HOURS."
            ),
        )
        parser.add_argument(
            "--failure-hours",
            type=int,
            default=None,
            help=(
                "How many hours of failed tasks to keep. Defaults to "
                "Q_TASK_FAILURE_RETENTION_HOURS."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be deleted without deleting it.",
        )

    def handle(self, *args, **options):
        success_hours = options["success_hours"]
        failure_hours = options["failure_hours"]
        if success_hours is None:
            success_hours = settings.Q_TASK_SUCCESS_RETENTION_HOURS
        if failure_hours is None:
            failure_hours = settings.Q_TASK_FAILURE_RETENTION_HOURS

        counts = purge_finished_tasks(
            success_hours=success_hours,
            failure_hours=failure_hours,
            dry_run=options["dry_run"],
        )
        # purge_finished_tasks clamps negatives to 0; show the window that was actually applied.
        verb = "Would delete" if counts["dry_run"] else "Deleted"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {counts['success']} successful and {counts['failure']} failed "
                f"Django-Q task record(s) "
                f"(successes kept {max(int(success_hours), 0)}h, "
                f"failures kept {max(int(failure_hours), 0)}h)."
            )
        )
