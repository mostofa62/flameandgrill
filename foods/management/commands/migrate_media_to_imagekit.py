"""Upload already-stored local product/category photos to ImageKit, in place.

New uploads go straight to ImageKit once the env vars are set (see
``flame_grill/imagekit_storage.py``); this command moves the files that are already on the
local disk — and points their database rows at the ImageKit paths — so nothing is left
behind on Render's ephemeral filesystem. Safe to re-run: rows already in the ImageKit
library (checked remotely) and full URLs are skipped, and a missing local file is
reported, not fatal.
"""

from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError

from flame_grill.imagekit_storage import ImageKitStorage

from foods.models import Category, Food


class Command(BaseCommand):
    help = "Upload existing local Food/Category photos to ImageKit and repoint their rows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be uploaded without uploading or touching the database.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        if not (getattr(settings, "IMAGEKIT_PRIVATE_KEY", "") and getattr(settings, "IMAGEKIT_URL_ENDPOINT", "")):
            raise CommandError(
                "ImageKit is not configured: set IMAGEKIT_PRIVATE_KEY and IMAGEKIT_URL_ENDPOINT "
                "(see .env.example), then re-run."
            )

        # Explicitly the ImageKit backend, not default_storage: migrating must work
        # even while IMAGEKIT_ENABLED=false keeps new uploads on regular local media.
        storage = ImageKitStorage()
        migrated = skipped = missing = 0
        for model, label in ((Food, "dish"), (Category, "category")):
            rows = model.objects.exclude(image__isnull=True).exclude(image="")
            for obj in rows:
                name = obj.image.name
                if name.startswith(("http://", "https://")) or storage.exists_remote(name):
                    skipped += 1
                    continue
                local_path = Path(settings.MEDIA_ROOT) / name
                if not local_path.is_file():
                    missing += 1
                    self.stdout.write(self.style.WARNING(f"Missing local file, skipping {label} #{obj.pk}: {name}"))
                    continue
                if dry_run:
                    migrated += 1
                    self.stdout.write(f"Would upload {label} #{obj.pk}: {name}")
                    continue
                try:
                    saved_name = storage.save(name, ContentFile(local_path.read_bytes(), name=local_path.name))
                except Exception as exc:
                    missing += 1
                    self.stdout.write(self.style.ERROR(f"Upload failed for {label} #{obj.pk} ({name}): {exc}"))
                    continue
                obj.image.name = saved_name
                obj.save(update_fields=["image"])
                migrated += 1
                self.stdout.write(f"Migrated {label} #{obj.pk}: {name} -> {saved_name}")

        verb = "Would migrate" if dry_run else "Migrated"
        self.stdout.write(
            self.style.SUCCESS(f"{verb}: {migrated} file(s), skipped {skipped} already-remote, {missing} missing/failed.")
        )
