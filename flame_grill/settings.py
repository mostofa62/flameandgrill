"""Django settings for the flame_grill project (Flame & Grill food ordering site)."""

from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, True))
environ.Env.read_env(BASE_DIR / ".env")

DEBUG = env("DEBUG")

DEV_SECRET_KEY = "django-insecure-flame-grill-dev-only-key"
# An empty value in a copied .env means "not set yet", so it must not blank the key.
SECRET_KEY = env("DJANGO_SECRET_KEY", default="") or DEV_SECRET_KEY
if not DEBUG and SECRET_KEY == DEV_SECRET_KEY:
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY before running with DEBUG=false.")

# Render publishes the public hostname of the service. Adding it automatically keeps a fresh
# deploy working before anyone has filled in ALLOWED_HOSTS by hand.
RENDER_EXTERNAL_HOSTNAME = env("RENDER_EXTERNAL_HOSTNAME", default="")

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
if RENDER_EXTERNAL_HOSTNAME:
    render_origin = f"https://{RENDER_EXTERNAL_HOSTNAME}"
    if render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(render_origin)

# A reverse proxy that strips a path prefix (for example /flameandgrill) needs Django to put
# that prefix back onto the URLs it generates. Leave empty when served at the domain root.
SITE_PATH_PREFIX = env("SITE_PATH_PREFIX", default="").rstrip("/")
if SITE_PATH_PREFIX and not SITE_PATH_PREFIX.startswith("/"):
    SITE_PATH_PREFIX = f"/{SITE_PATH_PREFIX}"
FORCE_SCRIPT_NAME = SITE_PATH_PREFIX or None

# Trust the proxy's forwarding headers so redirects and absolute URLs stay on https.
USE_X_FORWARDED_HOST = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "whitenoise.runserver_nostatic",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "solo",
    "users",
    "foods",
    "notifications",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "flame_grill.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "foods.context_processors.cart",
            ],
        },
    },
]

WSGI_APPLICATION = "flame_grill.wsgi.application"

# Prefer a single connection URL (Render's DATABASE_URL or a Neon POSTGRES_URL). Fall back to
# the individual POSTGRES_* values so an existing local .env keeps working.
DATABASE_URL = env("DATABASE_URL", default="") or env("POSTGRES_URL", default="")

if DATABASE_URL:
    DATABASES = {"default": env.db_url_config(DATABASE_URL)}
    DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=600)
    if (
        not DEBUG
        and env.bool("DB_SSL_REQUIRE", default=True)
        and DATABASES["default"].get("ENGINE", "").endswith("postgresql")
    ):
        DATABASES["default"].setdefault("OPTIONS", {}).setdefault("sslmode", "require")
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("POSTGRES_DB", default="flameandgrill"),
            "USER": env("POSTGRES_USER", default="postgres"),
            "PASSWORD": env("POSTGRES_PASSWORD", default=""),
            "HOST": env("DB_HOST", default=env("POSTGRES_HOST", default="localhost")),
            "PORT": env("POSTGRES_PORT", default="5432"),
            "CONN_MAX_AGE": env.int("DB_CONN_MAX_AGE", default=600),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = f"{SITE_PATH_PREFIX}/static/" if SITE_PATH_PREFIX else "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Product/category photos: ImageKit (https://imagekit.io) or regular local media, switchable
# by env var alone (restart/redeploy after changing it in .env or the Render dashboard):
#   IMAGEKIT_ENABLED unset  -> ImageKit when both keys below are set, else regular media
#   IMAGEKIT_ENABLED=false  -> regular local media for new uploads (photos already on ImageKit
#                              keep being served from the CDN; see HybridMediaStorage)
#   IMAGEKIT_ENABLED=true   -> ImageKit; both keys are then required
# The private key is server-only — never expose it to the browser. Get both keys from
# Dashboard -> Developer -> API keys / URL endpoints. Both-or-neither is enforced so a
# half-filled .env fails loudly instead of silently falling back to ephemeral disk.
def _resolve_imagekit_enabled(raw_value, private_key, url_endpoint):
    if bool(private_key) != bool(url_endpoint):
        raise ImproperlyConfigured(
            "Set both IMAGEKIT_PRIVATE_KEY and IMAGEKIT_URL_ENDPOINT (ImageKit dashboard -> "
            "Developer -> API keys), or neither to store uploads on the local filesystem."
        )
    configured = bool(private_key and url_endpoint)
    if raw_value is None or str(raw_value).strip() == "":
        return configured
    value = str(raw_value).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        enabled = True
    elif value in {"0", "false", "no", "off"}:
        enabled = False
    else:
        raise ImproperlyConfigured(f"IMAGEKIT_ENABLED must be true or false, got {raw_value!r}.")
    if enabled and not configured:
        raise ImproperlyConfigured(
            "IMAGEKIT_ENABLED=true requires both IMAGEKIT_PRIVATE_KEY and IMAGEKIT_URL_ENDPOINT."
        )
    return enabled


IMAGEKIT_PRIVATE_KEY = env("IMAGEKIT_PRIVATE_KEY", default="")
IMAGEKIT_URL_ENDPOINT = env("IMAGEKIT_URL_ENDPOINT", default="")
# Optional namespace folder inside the ImageKit library, e.g. "flameandgrill" -> /flameandgrill/foods/...
IMAGEKIT_FOLDER = env("IMAGEKIT_FOLDER", default="")
IMAGEKIT_ENABLED = _resolve_imagekit_enabled(
    env("IMAGEKIT_ENABLED", default=""), IMAGEKIT_PRIVATE_KEY, IMAGEKIT_URL_ENDPOINT
)

_DEFAULT_STORAGE_BACKEND = (
    "flame_grill.imagekit_storage.ImageKitStorage"
    if IMAGEKIT_ENABLED
    else "flame_grill.imagekit_storage.HybridMediaStorage"
    if IMAGEKIT_URL_ENDPOINT
    else "django.core.files.storage.FileSystemStorage"
)

STORAGES = {
    "default": {"BACKEND": _DEFAULT_STORAGE_BACKEND},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

MEDIA_PATH = "media/"
# The browser gets the routed prefix; the URLconf matches MEDIA_PATH on its own.
MEDIA_URL = f"{SITE_PATH_PREFIX}/{MEDIA_PATH}" if SITE_PATH_PREFIX else f"/{MEDIA_PATH}"
MEDIA_ROOT = BASE_DIR / "media"

AUTH_USER_MODEL = "users.User"
AUTHENTICATION_BACKENDS = ["users.backends.EmailOrPhoneBackend"]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "foods:home"
LOGOUT_REDIRECT_URL = "foods:home"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Outbound mail. The Email Settings row in the admin picks Console, Gmail API (HTTPS, works on
# Render), or SMTP (works on a VPS / paid plan). These env values are transport-independent
# fallbacks; Google OAuth values may also be entered in the admin or set here.
EMAIL_BACKEND = "notifications.backends.SiteEmailBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Flame & Grill <orders@flameandgrill.local>")
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=15)

GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", default="")
GOOGLE_REFRESH_TOKEN = env("GOOGLE_REFRESH_TOKEN", default="")

LOG_LEVEL = env("DJANGO_LOG_LEVEL", default="INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {name} {process:d} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
    },
}

# Cookies and transport security. Render terminates TLS at its proxy, so keep the redirect
# off by default (it can break Render's internal health check); enable it with an env var if
# the proxy does not already force https.
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=not DEBUG)
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)
X_FRAME_OPTIONS = "DENY"

# Optional one-time protection for /accounts/setup/. When set, the setup page requires
# ?token=... (or the same value in the form). Leave empty to allow first-run setup with
# no shell; the page still locks itself after the first superuser exists.
ADMIN_SETUP_TOKEN = env("ADMIN_SETUP_TOKEN", default="")
