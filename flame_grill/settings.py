"""Django settings for the flame_grill project (Flame & Grill food ordering site)."""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, True))
environ.Env.read_env(BASE_DIR / ".env")

# POSTGRES_HOST is host.docker.internal for containerised runs; DB_HOST overrides it
# when manage.py runs directly on the host, where that name does not resolve.
DATABASE_HOST = env("DB_HOST", default=env("POSTGRES_HOST", default="localhost"))

# Traefik strips /flameandgrill before the request reaches Django, so Django has to put
# that prefix back onto every URL it generates for the browser.
SITE_PATH_PREFIX = env("SITE_PATH_PREFIX", default="")
FORCE_SCRIPT_NAME = SITE_PATH_PREFIX or None

SECRET_KEY = env("DJANGO_SECRET_KEY", default="django-insecure-flame-grill-dev-only-key")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["*"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=["https://proto.cu.ac.bd"])

# Trust the headers Traefik sets so urls and redirects stay on https.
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
    "q",  # Django-Q task queue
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

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", default="flameandgrill"),
        "USER": env("POSTGRES_USER", default="postgres"),
        "PASSWORD": env("POSTGRES_PASSWORD", default=""),
        "HOST": DATABASE_HOST,
        "PORT": env("POSTGRES_PORT", default="5432"),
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

STATIC_URL = f"{SITE_PATH_PREFIX}/static/" if SITE_PATH_PREFIX else "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"
        if not DEBUG
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

MEDIA_PATH = "media/"
# The browser is given the routed prefix, while the URLconf matches MEDIA_PATH on its own:
# Traefik strips /flameandgrill before Django sees the request.
MEDIA_URL = f"{SITE_PATH_PREFIX}/{MEDIA_PATH}" if SITE_PATH_PREFIX else MEDIA_PATH
MEDIA_ROOT = BASE_DIR / "media"

AUTH_USER_MODEL = "users.User"
AUTHENTICATION_BACKENDS = ["users.backends.EmailOrPhoneBackend"]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "foods:home"
LOGOUT_REDIRECT_URL = "foods:home"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Outbound mail. The Email Settings row in the admin picks console or SMTP when the message
# actually leaves, so these are the transport-independent fallbacks behind it.
EMAIL_BACKEND = "notifications.backends.SiteEmailBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Flame & Grill <orders@flameandgrill.local>")
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=15)

# --- Django-Q (database-backed task queue) ---
# Uses Neon PostgreSQL as both the Django database and the task queue broker.
# Set Q_TASK_EAGER = True so tasks run synchronously in the web process
# (compatible with Render.com free tier which only supports a Web Service).
Q_DATABASE_URL = env("Q_DATABASE_URL", default=None)
Q_TASK_EAGER = env.bool("Q_TASK_EAGER", default=True)
Q_TASK_EAGER_PROPAGATES = env.bool("Q_TASK_EAGER_PROPAGATES", default=True)
# When Q_TASK_EAGER is True, the scheduler runs tasks immediately in the web process.
# The beat schedule below is kept for reference; with eager mode the scheduler
# simply executes tasks right away without needing a separate beat process.
Q_SCHEDULER_DATABASE_TABLE = True

# --- Celery configuration (kept for compatibility, but tasks run via Django-Q) ---
# When running with Django-Q eager mode, we still define Celery URLs so that
# `manage.py celery` commands don't crash, but the actual task execution
# is handled by Django-Q with Q_TASK_EAGER = True.
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/1")
CELERY_TASK_DEFAULT_QUEUE = "flameandgrill"
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=True)

NOTIFICATION_MAX_ATTEMPTS = env.int("NOTIFICATION_MAX_ATTEMPTS", default=5)
NOTIFICATION_RETRY_BASE_SECONDS = env.int("NOTIFICATION_RETRY_BASE_SECONDS", default=60)
NOTIFICATION_RETRY_MAX_SECONDS = env.int("NOTIFICATION_RETRY_MAX_SECONDS", default=3600)

# Django-Q handles the "send-due-notifications" task. With Q_TASK_EAGER=True the scheduler
# runs tasks immediately in the web process, so no separate beat process is needed.
# The schedule below is kept as a reference; with eager mode it executes right away.
