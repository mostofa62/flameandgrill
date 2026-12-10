"""Tests for the Django-Q task-log cleanup (notifications.maintenance).

The cleanup deletes *finished* Django-Q rows by age in batches, from one scheduled task —
these tests pin the rolling-window behaviour, the dry run, the zero/negative clamp and the
batch loop, using explicit retention values so they do not depend on the environment.
"""

import uuid
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from django_q.models import Task

from notifications.maintenance import purge_finished_tasks


def make_task(success, finished_hours_ago):
    """Create one finished Django-Q task row that stopped ``finished_hours_ago`` ago."""
    stopped = timezone.now() - timedelta(hours=finished_hours_ago)
    return Task.objects.create(
        id=uuid.uuid4().hex,
        name="notifications.tasks.deliver_notification",
        func="notifications.tasks.deliver_notification",
        started=stopped,
        stopped=stopped,
        success=success,
    )


class PurgeFinishedTasksTests(TestCase):
    def test_only_rows_outside_their_own_window_are_deleted(self):
        # Success window 24h, failure window 168h: a 25h-old success goes, a 25h-old
        # failure stays, and only the 169h-old failure goes.
        recent_success = make_task(success=True, finished_hours_ago=1)
        old_success = make_task(success=True, finished_hours_ago=25)
        old_failure = make_task(success=False, finished_hours_ago=25)
        ancient_failure = make_task(success=False, finished_hours_ago=169)

        counts = purge_finished_tasks(success_hours=24, failure_hours=168)

        self.assertEqual(counts["success"], 1)
        self.assertEqual(counts["failure"], 1)
        remaining = set(Task.objects.values_list("pk", flat=True))
        self.assertEqual(remaining, {recent_success.pk, old_failure.pk})
        self.assertNotIn(old_success.pk, remaining)
        self.assertNotIn(ancient_failure.pk, remaining)

    def test_rolling_window_slides_with_age(self):
        # A success finished 3h ago survives a 4h window; once it is 5h old the same
        # window deletes it (the hourly runs walk the cutoff forward one interval at a time).
        task = make_task(success=True, finished_hours_ago=3)
        self.assertEqual(purge_finished_tasks(success_hours=4, failure_hours=4)["success"], 0)

        Task.objects.filter(pk=task.pk).update(
            stopped=timezone.now() - timedelta(hours=5)
        )
        self.assertEqual(purge_finished_tasks(success_hours=4, failure_hours=4)["success"], 1)
        self.assertFalse(Task.objects.filter(pk=task.pk).exists())

    def test_dry_run_counts_without_deleting(self):
        make_task(success=True, finished_hours_ago=100)
        make_task(success=False, finished_hours_ago=100)

        counts = purge_finished_tasks(success_hours=24, failure_hours=24, dry_run=True)

        self.assertEqual(counts, {"success": 1, "failure": 1, "dry_run": True})
        self.assertEqual(Task.objects.count(), 2)

    def test_zero_and_negative_windows_clear_everything_finished(self):
        make_task(success=True, finished_hours_ago=0)
        make_task(success=False, finished_hours_ago=0)

        counts = purge_finished_tasks(success_hours=0, failure_hours=-5)

        self.assertEqual(counts["success"], 1)
        self.assertEqual(counts["failure"], 1)
        self.assertEqual(Task.objects.count(), 0)

    def test_batches_delete_more_rows_than_one_batch(self):
        for _ in range(5):
            make_task(success=True, finished_hours_ago=100)

        counts = purge_finished_tasks(success_hours=24, failure_hours=24, batch_size=2)

        self.assertEqual(counts["success"], 5)
        self.assertEqual(Task.objects.count(), 0)

    @override_settings(Q_TASK_SUCCESS_RETENTION_HOURS=10, Q_TASK_FAILURE_RETENTION_HOURS=10)
    def test_retention_defaults_come_from_settings(self):
        make_task(success=True, finished_hours_ago=11)
        make_task(success=False, finished_hours_ago=9)

        counts = purge_finished_tasks()

        self.assertEqual(counts["success"], 1)
        self.assertEqual(counts["failure"], 0)
        self.assertEqual(Task.objects.count(), 1)

    def test_command_reports_the_applied_window(self):
        make_task(success=True, finished_hours_ago=100)
        out = StringIO()

        call_command("purge_q_tasks", success_hours=-1, failure_hours=24, stdout=out)

        # Negative input is clamped to 0 by the purge, and the message must say so.
        self.assertIn("Deleted 1 successful and 0 failed", out.getvalue())
        self.assertIn("successes kept 0h, failures kept 24h", out.getvalue())
        self.assertEqual(Task.objects.count(), 0)
