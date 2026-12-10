from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.urls import path, reverse_lazy

from . import views
from .forms import PasswordResetRequestForm, SetNewPasswordForm, StyledAuthenticationForm

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html",
            authentication_form=StyledAuthenticationForm,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register, name="register"),
    path("setup/", views.setup_admin, name="setup_admin"),
    path("profile/", views.profile, name="profile"),
    # Changing a password: the customer proves the mailbox with an emailed code, never the old
    # password, so this is the project's view rather than Django's PasswordChangeView - which
    # would ask for it. The templates get their own names because the admin's "Change password"
    # link uses Django's defaults, and this project's template folder is searched first.
    path("password/change/", views.password_change, name="password_change"),
    path(
        "password/change/done/",
        login_required(
            auth_views.PasswordChangeDoneView.as_view(
                template_name="registration/customer_password_change_done.html"
            )
        ),
        name="password_change_done",
    ),
    # A guest order leaves an account with no password, and this is how its owner gets one: the
    # link in the confirmation email lands on the confirm step, the sign-in page's forgot link
    # starts at the beginning. Namespaced URLs need spelling out - Django's own defaults point
    # at unqualified names.
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            form_class=PasswordResetRequestForm,
            success_url=reverse_lazy("accounts:password_reset_done"),
        ),
        name="password_reset",
    ),
    path("password-reset/sent/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "password-reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            form_class=SetNewPasswordForm,
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetCompleteView.as_view(),
        name="password_reset_complete",
    ),
]
