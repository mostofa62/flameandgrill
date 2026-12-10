from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.static import serve

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include(("users.urls", "accounts"), namespace="accounts")),
    path("", include("foods.urls")),
    # Nothing in front of Django holds the uploads — the reverse proxy only routes, and
    # WhiteNoise only knows the static folder — so this process has to hand out what the admin
    # uploads. serve() joins each path onto MEDIA_ROOT, which keeps a request from climbing
    # out of it.
    path(f"{settings.MEDIA_PATH}<path:path>", serve, {"document_root": settings.MEDIA_ROOT}),
]
