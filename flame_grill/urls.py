from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.static import serve

from users.admin_tools import seed_tools
from .health import health

urlpatterns = [
    path("health/", health, name="health"),
    path("admin/seed-tools/", admin.site.admin_view(seed_tools), name="admin_seed_tools"),
    path("admin/", admin.site.urls),
    path("accounts/", include(("users.urls", "accounts"), namespace="accounts")),
    path("", include("foods.urls")),
    # Nothing in front of Django holds the uploads – the reverse proxy only routes, and
    # WhiteNoise only knows the static folder – so this process has to hand out what the admin
    # uploads. serve() joins each path onto MEDIA_ROOT, which keeps a request from climbing
    # out of it.
    path(f"{settings.MEDIA_PATH}<path:path>", serve, {"document_root": settings.MEDIA_ROOT}),
]
