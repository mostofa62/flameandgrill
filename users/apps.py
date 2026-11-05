from django.apps import AppConfig


class UsersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "users"

    def ready(self):
        from django.contrib import admin

        from .forms import AdminSignInForm

        # Swapped in rather than patching AdminAuthenticationForm's fields, because the
        # placeholder has to follow the site's currency and so can only be decided per render.
        admin.site.login_form = AdminSignInForm
