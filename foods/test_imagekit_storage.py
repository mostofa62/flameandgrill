"""ImageKit storage backend + media migration command tests (no network, no real keys).

The SDK client is faked, mirroring the real surface the storage relies on:
``files.upload(file, file_name, folder, tags, use_unique_file_name)`` returning an object
with ``file_path``/``file_id``/``url``, ``files.delete(file_id)`` and
``assets.list(path=...)`` returning ``File``-shaped objects.
"""

from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from flame_grill.imagekit_storage import HybridMediaStorage, ImageKitStorage
from flame_grill.settings import _resolve_imagekit_enabled

from .models import Category, Food


class FakeFiles:
    def __init__(self, library):
        self.library = library  # list of SimpleNamespace(file_id, file_path, size, url)
        self.uploads = []
        self.deleted = []

    def upload(self, *, file, file_name, folder="/", tags=None, use_unique_file_name=True, **kwargs):
        self.uploads.append(
            {"file": file, "file_name": file_name, "folder": folder, "tags": tags, "use_unique_file_name": use_unique_file_name}
        )
        path = f"{folder.rstrip('/')}/{file_name}"
        if use_unique_file_name and any(item.file_path == path for item in self.library):
            stem, dot, ext = file_name.partition(".")
            path = f"{folder.rstrip('/')}/{stem}_abc123{dot}{ext}" if dot else f"{path}_abc123"
        asset = SimpleNamespace(
            file_id=f"id-{len(self.library) + 1}",
            file_path=path,
            size=len(file),
            url=f"https://ik.imagekit.io/testid{path}",
        )
        self.library.append(asset)
        return asset

    def delete(self, file_id):
        self.deleted.append(file_id)
        self.library[:] = [item for item in self.library if item.file_id != file_id]


class FakeAssets:
    def __init__(self, library):
        self.library = library

    def list(self, *, path=None, **kwargs):
        if path is None:
            return list(self.library)
        return [item for item in self.library if item.file_path.startswith(path.rstrip("/") + "/") or item.file_path == path]


class FakeImageKitClient:
    def __init__(self):
        self.library = []
        self.files = FakeFiles(self.library)
        self.assets = FakeAssets(self.library)


def make_storage(client=None, folder="flame-grill", **kwargs):
    return ImageKitStorage(
        private_key="private_test_key",
        url_endpoint="https://ik.imagekit.io/testid/",
        folder=folder,
        client=client or FakeImageKitClient(),
        **kwargs,
    )


class ImageKitStorageTests(SimpleTestCase):
    def test_save_uploads_under_prefixed_folder_and_returns_remote_path(self):
        client = FakeImageKitClient()
        storage = make_storage(client)
        saved = storage.save("foods/dish.jpg", ContentFile(b"jpeg-bytes", name="dish.jpg"))
        # Relative (no leading "/"): validate_file_name() in Storage.save() rejects absolute paths.
        self.assertEqual(saved, "flame-grill/foods/dish.jpg")
        [upload] = client.files.uploads
        self.assertEqual(upload["file"], b"jpeg-bytes")
        self.assertEqual(upload["file_name"], "dish.jpg")
        self.assertEqual(upload["folder"], "/flame-grill/foods")
        self.assertEqual(upload["tags"], ["foods"])
        self.assertTrue(upload["use_unique_file_name"])

    def test_save_without_folder_prefix(self):
        storage = make_storage(folder="")
        saved = storage.save("categories/kebab.jpg", ContentFile(b"x", name="kebab.jpg"))
        self.assertEqual(saved, "categories/kebab.jpg")

    def test_second_save_of_same_name_gets_unique_remote_name(self):
        storage = make_storage(folder="")
        first = storage.save("foods/dish.jpg", ContentFile(b"one", name="dish.jpg"))
        second = storage.save("foods/dish.jpg", ContentFile(b"two", name="dish.jpg"))
        self.assertEqual(first, "foods/dish.jpg")
        self.assertNotEqual(first, second)
        self.assertTrue(second.startswith("foods/dish"))

    def test_url_for_remote_legacy_and_full_url_names(self):
        storage = make_storage()
        self.assertEqual(storage.url("/flame-grill/foods/dish.jpg"), "https://ik.imagekit.io/testid/flame-grill/foods/dish.jpg")
        self.assertEqual(storage.url("/foods/my dish.jpg"), "https://ik.imagekit.io/testid/foods/my%20dish.jpg")
        # A name with no local file resolves to the CDN …
        self.assertEqual(storage.url("foods/only-remote.jpg"), "https://ik.imagekit.io/testid/foods/only-remote.jpg")
        # … while a legacy name whose file is still on local disk keeps resolving locally.
        with TemporaryDirectory() as tmp:
            local = Path(tmp) / "foods" / "old.jpg"
            local.parent.mkdir(parents=True)
            local.write_bytes(b"old")
            with override_settings(MEDIA_ROOT=tmp):
                self.assertEqual(storage.url("foods/old.jpg"), "/media/foods/old.jpg")
        self.assertEqual(storage.url("https://cdn.example.com/a.jpg"), "https://cdn.example.com/a.jpg")
        self.assertEqual(storage.url(""), "")

    def test_transformed_url_only_transforms_remote_files(self):
        storage = make_storage()
        self.assertEqual(
            storage.transformed_url("/foods/dish.jpg", width=800),
            "https://ik.imagekit.io/testid/foods/dish.jpg?tr=w-800,q-auto,f-auto",
        )
        self.assertEqual(
            storage.transformed_url("/foods/dish.jpg", width=200, height=100, quality="80", fmt="webp"),
            "https://ik.imagekit.io/testid/foods/dish.jpg?tr=w-200,h-100,q-80,f-webp",
        )
        with TemporaryDirectory() as tmp:
            local = Path(tmp) / "foods" / "local.jpg"
            local.parent.mkdir(parents=True)
            local.write_bytes(b"local")
            with override_settings(MEDIA_ROOT=tmp):
                self.assertEqual(storage.transformed_url("foods/local.jpg", width=800), "/media/foods/local.jpg")

    def test_exists_size_and_delete_use_remote_lookup(self):
        client = FakeImageKitClient()
        storage = make_storage(client, folder="")
        with TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            storage.save("foods/dish.jpg", ContentFile(b"12345", name="dish.jpg"))
            self.assertTrue(storage.exists("foods/dish.jpg"))
            self.assertFalse(storage.exists("foods/missing.jpg"))
            self.assertEqual(storage.size("foods/dish.jpg"), 5)

            storage.delete("foods/dish.jpg")
            self.assertEqual(client.files.deleted, ["id-1"])
            self.assertFalse(storage.exists("foods/dish.jpg"))
            # Deleting again is a no-op, matching FileSystemStorage.
            storage.delete("foods/dish.jpg")
            self.assertEqual(client.files.deleted, ["id-1"])

    def test_open_downloads_remote_file(self):
        storage = make_storage(folder="")

        class FakeResponse:
            def read(self):
                return b"downloaded"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_response = FakeResponse()
        with patch("flame_grill.imagekit_storage.urlopen", return_value=fake_response) as mock_open:
            opened = storage._open("/foods/dish.jpg")
        self.assertEqual(opened.read(), b"downloaded")
        mock_open.assert_called_once_with("https://ik.imagekit.io/testid/foods/dish.jpg", timeout=60)

    def test_listdir_splits_dirs_and_files(self):
        client = FakeImageKitClient()
        storage = make_storage(client, folder="")
        storage.save("foods/a.jpg", ContentFile(b"x", name="a.jpg"))
        storage.save("foods/sub/b.jpg", ContentFile(b"x", name="b.jpg"))
        with TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            dirs, files = storage.listdir("foods")
        self.assertEqual(dirs, ["sub"])
        self.assertEqual(files, ["a.jpg"])

    def test_get_available_name_does_not_probe_remote(self):
        storage = make_storage()
        self.assertEqual(storage.get_available_name("foods/dish.jpg"), "foods/dish.jpg")


@override_settings(MEDIA_URL="/media/")
class FoodImageUrlTests(SimpleTestCase):
    def _food(self, image_name):
        food = Food(name="Smoked Beef", price=Decimal("620.00"))
        food.image.name = image_name
        return food

    def test_local_storage_fallback_returns_original_url(self):
        # Under the default (filesystem) test storage there is no transformed_url,
        # so every sized property must be the plain MEDIA_URL link.
        food = self._food("foods/dish.jpg")
        if hasattr(food.image.storage, "transformed_url"):
            self.skipTest("ImageKit storage is active in this environment")
        self.assertEqual(food.image_url, "/media/foods/dish.jpg")
        self.assertEqual(food.card_image_url, food.image_url)
        self.assertEqual(food.thumbnail_url, food.image_url)
        self.assertEqual(food.detail_image_url, food.image_url)

    def test_no_image_gives_none(self):
        food = Food(name="No Photo", price=Decimal("10.00"))
        self.assertIsNone(food.image_url)
        self.assertIsNone(food.card_image_url)
        self.assertIsNone(food.thumbnail_url)
        self.assertIsNone(food.detail_image_url)


class FakeStorageForCommand:
    def __init__(self):
        self.saved = []

    def save(self, name, content):
        self.saved.append((name, content.read()))
        return "flame-grill/" + name.lstrip("/")

    def exists_remote(self, name):
        return name.startswith("flame-grill/")


@override_settings(IMAGEKIT_PRIVATE_KEY="private_test_key", IMAGEKIT_URL_ENDPOINT="https://ik.imagekit.io/testid")
class MigrateMediaCommandTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        category = Category.objects.create(name="Charcoal Grill")
        self.food = Food.objects.create(category=category, name="Brisket", price=Decimal("620.00"))
        self.food.image.name = "foods/brisket.jpg"
        self.food.save(update_fields=["image"])
        local = Path(self.tmp.name) / "foods" / "brisket.jpg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"local-bytes")

    def _run(self, fake_storage, *args):
        # The command builds its own ImageKitStorage (works even when the toggle
        # has regular media selected), so patch the class, not default_storage.
        with override_settings(MEDIA_ROOT=self.tmp.name), patch(
            "foods.management.commands.migrate_media_to_imagekit.ImageKitStorage", return_value=fake_storage
        ):
            call_command("migrate_media_to_imagekit", *args)

    def test_uploads_local_file_and_repoints_row(self):
        fake = FakeStorageForCommand()
        self._run(fake)
        self.assertEqual(fake.saved, [("foods/brisket.jpg", b"local-bytes")])
        self.food.refresh_from_db()
        self.assertEqual(self.food.image.name, "flame-grill/foods/brisket.jpg")

    def test_dry_run_touches_nothing(self):
        fake = FakeStorageForCommand()
        self._run(fake, "--dry-run")
        self.assertEqual(fake.saved, [])
        self.food.refresh_from_db()
        self.assertEqual(self.food.image.name, "foods/brisket.jpg")

    def test_skips_rows_already_on_imagekit(self):
        self.food.image.name = "flame-grill/foods/brisket.jpg"
        self.food.save(update_fields=["image"])
        fake = FakeStorageForCommand()
        self._run(fake)
        self.assertEqual(fake.saved, [])


class ResolveImageKitEnabledTests(SimpleTestCase):
    """The IMAGEKIT_ENABLED env switch: unset = auto from the keys, false = regular media."""

    def test_auto_follows_keys(self):
        self.assertTrue(_resolve_imagekit_enabled("", "pk", "https://ik.imagekit.io/x"))
        self.assertTrue(_resolve_imagekit_enabled(None, "pk", "https://ik.imagekit.io/x"))
        self.assertFalse(_resolve_imagekit_enabled("", "", ""))

    def test_explicit_false_forces_regular_media_even_with_keys(self):
        self.assertFalse(_resolve_imagekit_enabled("false", "pk", "https://ik.imagekit.io/x"))
        self.assertFalse(_resolve_imagekit_enabled("0", "", ""))

    def test_explicit_true_with_keys(self):
        self.assertTrue(_resolve_imagekit_enabled("true", "pk", "https://ik.imagekit.io/x"))

    def test_explicit_true_without_keys_is_an_error(self):
        with self.assertRaises(ImproperlyConfigured):
            _resolve_imagekit_enabled("true", "", "")

    def test_half_set_keys_is_an_error_either_way(self):
        with self.assertRaises(ImproperlyConfigured):
            _resolve_imagekit_enabled("", "pk", "")
        with self.assertRaises(ImproperlyConfigured):
            _resolve_imagekit_enabled("false", "", "https://ik.imagekit.io/x")

    def test_garbage_value_is_an_error(self):
        with self.assertRaises(ImproperlyConfigured):
            _resolve_imagekit_enabled("banana", "pk", "https://ik.imagekit.io/x")


class HybridMediaStorageTests(SimpleTestCase):
    """Regular-media mode (IMAGEKIT_ENABLED=false): local writes, CDN reads for remote files."""

    def make_storage(self, tmp, url_endpoint="https://ik.imagekit.io/testid"):
        return HybridMediaStorage(url_endpoint=url_endpoint, location=tmp, base_url="/media/")

    def test_save_writes_locally_and_url_is_local(self):
        with TemporaryDirectory() as tmp:
            storage = self.make_storage(tmp)
            saved = storage.save("foods/dish.jpg", ContentFile(b"local", name="dish.jpg"))
            self.assertEqual(saved, "foods/dish.jpg")
            self.assertEqual((Path(tmp) / "foods" / "dish.jpg").read_bytes(), b"local")
            self.assertEqual(storage.url("foods/dish.jpg"), "/media/foods/dish.jpg")
            # Local files are never transformed.
            self.assertEqual(storage.transformed_url("foods/dish.jpg", width=800), "/media/foods/dish.jpg")

    def test_missing_local_file_falls_back_to_cdn(self):
        with TemporaryDirectory() as tmp:
            storage = self.make_storage(tmp)
            self.assertEqual(storage.url("foods/remote.jpg"), "https://ik.imagekit.io/testid/foods/remote.jpg")
            self.assertEqual(
                storage.transformed_url("foods/remote.jpg", width=800),
                "https://ik.imagekit.io/testid/foods/remote.jpg?tr=w-800,q-auto,f-auto",
            )

    def test_without_endpoint_missing_file_stays_local_url(self):
        with TemporaryDirectory() as tmp:
            storage = self.make_storage(tmp, url_endpoint="")
            self.assertEqual(storage.url("foods/missing.jpg"), "/media/foods/missing.jpg")
            self.assertEqual(storage.transformed_url("foods/missing.jpg", width=800), "/media/foods/missing.jpg")
