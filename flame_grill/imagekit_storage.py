"""Django storage backend that uploads media to ImageKit.io via the ``imagekitio`` SDK.

Selected by ``flame_grill/settings.py`` according to ``IMAGEKIT_ENABLED`` (unset = on when
both ``IMAGEKIT_PRIVATE_KEY`` and ``IMAGEKIT_URL_ENDPOINT`` are set). When ImageKit is
switched off but an endpoint is configured, :class:`HybridMediaStorage` takes regular local
media writes while still serving already-uploaded photos from the CDN, so flipping back to
regular media does not break existing ImageKit images. With no ImageKit configuration at
all, uploads stay on the plain local filesystem, so development and tests need no account.

Naming: ``_save`` returns ImageKit's ``file_path`` without its leading ``/`` (for example
``foods/dish.jpg``, or ``flameandgrill/foods/dish.jpg`` when ``IMAGEKIT_FOLDER`` is set) —
Django's ``Storage.save()`` validates returned names and rejects absolute paths. A name
therefore looks exactly like a legacy local one, so ``url()``/``exists()`` resolve it at
lookup time: a local file under ``MEDIA_ROOT`` wins (pre-ImageKit uploads keep being served
locally), otherwise the name is treated as an ImageKit path and served from the CDN. Run
``migrate_media_to_imagekit`` to upload the local files and repoint their rows for good.
"""

import logging
import posixpath
from io import BytesIO
from urllib.parse import quote
from urllib.request import urlopen

from django.conf import settings
from django.core.files import File
from django.core.files.storage import FileSystemStorage, Storage

logger = logging.getLogger(__name__)


class ImageKitStorage(Storage):
    """Uploads, serves, looks up and deletes files in an ImageKit media library."""

    def __init__(self, private_key=None, url_endpoint=None, folder=None, client=None, **kwargs):
        # Stored in plain attributes (not the settings module) so tests and the
        # STORAGES OPTIONS dict can inject a fake client / endpoint.
        self.private_key = private_key if private_key is not None else getattr(settings, "IMAGEKIT_PRIVATE_KEY", "")
        self.url_endpoint = (
            url_endpoint if url_endpoint is not None else getattr(settings, "IMAGEKIT_URL_ENDPOINT", "")
        ).rstrip("/")
        self.folder = (folder if folder is not None else getattr(settings, "IMAGEKIT_FOLDER", "")).strip("/")
        self._client = client

    @property
    def client(self):
        if self._client is None:
            # Imported lazily: this module is importable (and the local-disk fallback
            # selectable) whether or not the SDK is installed yet.
            from imagekitio import ImageKit

            self._client = ImageKit(private_key=self.private_key)
        return self._client

    # --- name handling ---------------------------------------------------------------

    @staticmethod
    def _is_url(name):
        return bool(name) and name.startswith(("http://", "https://"))

    def _clean(self, name):
        return name.replace("\\", "/").strip("/")

    def _local_path(self, name):
        from pathlib import Path

        return Path(settings.MEDIA_ROOT) / self._clean(name)

    def _has_prefix(self, clean):
        return bool(self.folder) and (clean == self.folder or clean.startswith(self.folder + "/"))

    def _is_remote(self, name):
        """Whether ``name`` should be treated as an ImageKit path rather than a local file.

        A leading ``/`` (never stored by ``_save`` itself, but accepted) or the
        ``IMAGEKIT_FOLDER`` prefix always means remote; otherwise an existing local
        file wins and anything else is assumed to live on the CDN.
        """
        if not name or self._is_url(name):
            return True
        if name.startswith("/"):
            return True
        clean = self._clean(name)
        if self._has_prefix(clean):
            return True
        return not self._local_path(clean).exists()

    def _split_name(self, name):
        """``foods/sub/dish.jpg`` -> folder ``/<IMAGEKIT_FOLDER>/foods/sub``, file ``dish.jpg``."""
        clean = self._clean(name)
        parts = [part for part in (self.folder, posixpath.dirname(clean)) if part]
        folder = "/" + "/".join(parts) if parts else "/"
        return folder, posixpath.basename(clean)

    def _remote_path(self, name):
        return "/" + self._clean(name)

    def _find_remote_file(self, name):
        """The ImageKit ``File`` for a path, or ``None``."""
        path = self._remote_path(name)
        try:
            assets = self.client.assets.list(path=path)
        except Exception:
            logger.warning("ImageKit lookup failed for %s", path, exc_info=True)
            return None
        for asset in assets or []:
            if getattr(asset, "file_path", None) == path and getattr(asset, "file_id", None):
                return asset
        return None

    def exists_remote(self, name):
        """True if ImageKit already holds this file (used by the migration command)."""
        if not name or self._is_url(name):
            return False
        return self._find_remote_file(name) is not None

    # --- Storage API -----------------------------------------------------------------

    def get_available_name(self, name, max_length=None):
        # No remote exists-probe per save: the SDK is told to use a unique file name
        # (``use_unique_file_name=True`` in _save), so a clash renames the upload and
        # _save returns the name ImageKit actually stored.
        return name

    def _save(self, name, content):
        folder, file_name = self._split_name(name)
        # The first folder segment below any IMAGEKIT_FOLDER prefix is the upload_to()
        # folder (``foods``, ``categories``) — a handy tag in the ImageKit dashboard.
        segments = [s for s in folder.strip("/").split("/") if s]
        prefix_segments = [s for s in self.folder.split("/") if s]
        if segments[: len(prefix_segments)] == prefix_segments:
            segments = segments[len(prefix_segments):]
        tags = [segments[0]] if segments else []
        try:
            content.seek(0)
        except Exception:
            pass
        data = content.read()
        response = self.client.files.upload(
            file=data,
            file_name=file_name,
            folder=folder,
            tags=tags,
            use_unique_file_name=True,
        )
        file_path = getattr(response, "file_path", None) or f"{folder.rstrip('/')}/{file_name}"
        logger.info("Uploaded %s to ImageKit as %s (file_id=%s)", name, file_path, getattr(response, "file_id", ""))
        # Relative, as Storage.save() requires: validate_file_name() rejects "/…".
        return file_path.lstrip("/")

    def _open(self, name, mode="rb"):
        if "w" in mode or "x" in mode or "a" in mode:
            raise ValueError("ImageKitStorage is read-only for opening files; save() uploads instead.")
        if self._is_remote(name):
            url = name if self._is_url(name) else self.url(name)
            with urlopen(url, timeout=60) as response:
                data = response.read()
            return File(BytesIO(data), name=name)
        # Legacy local file.
        return File(open(self._local_path(name), "rb"), name=name)

    def delete(self, name):
        if not name:
            return
        if self._is_url(name):
            logger.warning("Cannot delete %s by URL; deleting from ImageKit needs its file path.", name)
            return
        clean = self._clean(name)
        local_path = self._local_path(clean)
        if not (name.startswith("/") or self._has_prefix(clean)) and local_path.exists():
            # Plain legacy file that never reached ImageKit.
            try:
                local_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not delete local legacy file %s", name, exc_info=True)
            return
        asset = self._find_remote_file(clean)
        if asset is None:
            return
        try:
            self.client.files.delete(asset.file_id)
            logger.info("Deleted %s from ImageKit (file_id=%s)", name, asset.file_id)
        except Exception:
            logger.warning("Could not delete %s from ImageKit (file_id=%s)", name, asset.file_id, exc_info=True)

    def exists(self, name):
        if not name:
            return False
        if self._is_url(name):
            return False
        if self._is_remote(name):
            return self._find_remote_file(name) is not None
        return True  # local file exists (that is why it resolved as local)

    def size(self, name):
        if not self._is_remote(name):
            return self._local_path(name).stat().st_size
        asset = self._find_remote_file(name)
        if asset is None:
            raise FileNotFoundError(name)
        return asset.size

    def listdir(self, path):
        clean = self._clean(path)
        local_dir = self._local_path(clean) if clean else None
        if local_dir is not None and local_dir.is_dir() and not self._has_prefix(clean):
            dirs = sorted(p.name for p in local_dir.iterdir() if p.is_dir())
            files = sorted(p.name for p in local_dir.iterdir() if p.is_file())
            return dirs, files
        if self._has_prefix(clean) or clean.startswith("/"):
            prefix = "/" + clean + "/" if clean else "/"
        elif self.folder:
            prefix = f"/{self.folder}/" + (clean + "/" if clean else "")
        else:
            prefix = "/" + (clean + "/" if clean else "")
        try:
            assets = self.client.assets.list(path=prefix)
        except Exception:
            logger.warning("ImageKit listdir failed for %s", path, exc_info=True)
            return [], []
        dirs, files = set(), []
        for asset in assets or []:
            file_path = getattr(asset, "file_path", "") or ""
            rest = file_path[len(prefix):] if file_path.startswith(prefix) else ""
            if not rest:
                continue
            head, _, tail = rest.partition("/")
            if tail:
                dirs.add(head)
            elif getattr(asset, "file_id", None):
                files.append(head)
        return sorted(dirs), sorted(files)

    # --- URLs --------------------------------------------------------------------------

    def _cdn_url(self, name):
        return f"{self.url_endpoint}{quote(self._remote_path(name), safe='/')}"

    def url(self, name):
        if not name:
            return ""
        if self._is_url(name):
            return name
        if not self._is_remote(name):
            # Legacy local upload: keep serving it from MEDIA_URL so files uploaded
            # before ImageKit was enabled do not turn into CDN 404s.
            return f"{settings.MEDIA_URL}{quote(self._clean(name), safe='/')}"
        return self._cdn_url(name)

    def transformed_url(self, name, width=None, height=None, quality="auto", fmt="auto"):
        """CDN URL with ImageKit transformations (``?tr=w-800,q-auto,f-auto``).

        Falls back to :meth:`url` for legacy local files and full URLs, which the
        CDN has never seen.
        """
        base = self.url(name)
        if not name or self._is_url(name) or not self._is_remote(name):
            return base
        parts = []
        if width:
            parts.append(f"w-{int(width)}")
        if height:
            parts.append(f"h-{int(height)}")
        if quality:
            parts.append(f"q-{quality}")
        if fmt:
            parts.append(f"f-{fmt}")
        if not parts:
            return base
        return f"{base}?tr={','.join(parts)}"


class HybridMediaStorage(FileSystemStorage):
    """Regular local media, with a CDN read fallback for ImageKit-hosted files.

    Used when ImageKit uploads are switched off (``IMAGEKIT_ENABLED=false``) but an
    endpoint is still configured: new uploads write to ``MEDIA_ROOT`` as usual, while
    names that are not on local disk — photos uploaded earlier while ImageKit was on —
    are served from the ImageKit CDN instead of 404ing. Transformations likewise only
    apply to those CDN-served names.
    """

    def __init__(self, url_endpoint=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.url_endpoint = (
            url_endpoint if url_endpoint is not None else getattr(settings, "IMAGEKIT_URL_ENDPOINT", "")
        ).rstrip("/")

    def _is_remote_only(self, name):
        return bool(self.url_endpoint) and not self.exists(name)

    def url(self, name):
        if not name:
            return ""
        if name.startswith(("http://", "https://")):
            return name
        if self._is_remote_only(name):
            return f"{self.url_endpoint}/{quote(name.lstrip('/'), safe='/')}"
        return super().url(name)

    def transformed_url(self, name, width=None, height=None, quality="auto", fmt="auto"):
        base = self.url(name)
        if not name or name.startswith(("http://", "https://")) or not self._is_remote_only(name):
            return base
        parts = []
        if width:
            parts.append(f"w-{int(width)}")
        if height:
            parts.append(f"h-{int(height)}")
        if quality:
            parts.append(f"q-{quality}")
        if fmt:
            parts.append(f"f-{fmt}")
        if not parts:
            return base
        return f"{base}?tr={','.join(parts)}"
