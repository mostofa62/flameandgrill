from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from foods.models import Order, SiteSetting
from notifications.outbox import queue_welcome_email

from .forms import ProfileForm, RegisterForm, SetupSuperUserForm, StorefrontPasswordChangeForm
from .groups import make_customer
from .models import OtpChallenge, OtpSetting
from .otp import send_change_password_code


def register(request):
    if request.user.is_authenticated:
        return redirect("foods:home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        make_customer(user)
        # Welcome mail is queued after commit like every other transactional
        # email: a provider failure is recorded in the admin, never allowed
        # to roll back or break a registration that already succeeded.
        transaction.on_commit(lambda: queue_welcome_email(user))
        login(request, user)
        messages.success(
            request, f"Welcome to {SiteSetting.get_solo().site_name}, {user.get_short_name()}!"
        )
        return redirect("foods:home")
    return render(request, "registration/register.html", {"form": form})


@never_cache
@require_http_methods(["GET", "POST"])
def setup_admin(request):
    """Create the first superuser from the browser when no shell is available.

    This only works before any superuser exists. Once one exists, the page locks.
    If ADMIN_SETUP_TOKEN is set, the request must include the same token.
    """
    User = get_user_model()
    if User.objects.filter(is_superuser=True).exists():
        messages.info(request, "An admin account already exists. Sign in instead.")
        return redirect("accounts:login")

    if request.user.is_authenticated:
        return redirect("foods:home")

    required_token = (getattr(settings, "ADMIN_SETUP_TOKEN", "") or "").strip()
    supplied_token = (request.POST.get("setup_token") or request.GET.get("token") or "").strip()
    token_ok = (not required_token) or (supplied_token == required_token)

    form = SetupSuperUserForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not token_ok:
            form.add_error(None, "The setup token is missing or incorrect.")
        else:
            with transaction.atomic():
                if User.objects.filter(is_superuser=True).exists():
                    messages.info(request, "An admin account already exists. Sign in instead.")
                    return redirect("accounts:login")
                user = form.save()
            login(request, user, backend="users.backends.EmailOrPhoneBackend")
            messages.success(request, f"Admin account created. Welcome, {user.get_short_name()}.")
            return redirect("/admin/")
    return render(
        request,
        "registration/setup_admin.html",
        {
            "form": form,
            "setup_token_required": bool(required_token),
            "setup_token_value": supplied_token if required_token else "",
            "setup_token_ok": token_ok,
        },
    )


@login_required
def profile(request):
    """The customer's own account page: the three details sign-up collected."""
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        messages.success(request, f"Saved, {user.get_short_name()}")
        return redirect("accounts:profile")
    return render(
        request,
        "registration/profile.html",
        {
            "form": form,
            "order_count": Order.objects.filter(user=request.user).count(),
            "otp": OtpSetting.get_solo(),
        },
    )


@login_required
def password_change(request):
    """Choose a new password, proved by the code in the customer's mailbox instead of the old one.

    Three things can come back from this page: a request for a code, a submission of one with the
    new password, or - when the site has the switch off - just the new password.
    """
    setting = OtpSetting.get_solo()
    if request.method == "POST" and request.POST.get("action") == "send":
        state, seconds = send_change_password_code(request.user)
        if state == "sent":
            minutes = setting.expires_minutes
            messages.success(
                request,
                f"A code is on its way to {request.user.email}. It works for "
                f"{minutes} minute{'' if minutes == 1 else 's'} and can be used once.",
            )
        elif state == "cooling":
            messages.warning(
                request,
                f"You just asked for one. Another can go out in {seconds} "
                f"second{'' if seconds == 1 else 's'}.",
            )
        elif state == "spent":
            messages.error(request, "This account has had its codes for today. Try again tomorrow.")
        else:
            messages.info(request, "The site is not asking for emailed codes right now.")
        return redirect("accounts:password_change")

    form = StorefrontPasswordChangeForm(
        request.user, request.POST or None, require_code=setting.enabled
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        # This browser keeps working; the other sessions of the account are flushed when the
        # password moves, which is the trade for not asking for the old one.
        update_session_auth_hash(request, form.user)
        messages.success(request, "Password changed.")
        return redirect("accounts:password_change_done")

    challenge = OtpChallenge.current(request.user) if setting.enabled else None
    live = bool(challenge and challenge.is_live())
    seconds_left = challenge.seconds_left() if live else 0
    return render(
        request,
        "registration/customer_password_change_form.html",
        {
            "form": form,
            "otp": setting,
            "code_is_live": live,
            "code_seconds_left": seconds_left,
            # The same number the ticker will show, already as 4:58, so the page reads right
            # before the script has run.
            "code_left_text": f"{seconds_left // 60}:{seconds_left % 60:02d}",
            "code_window": challenge.window_seconds() if live else 0,
            "resend_in": OtpChallenge.resend_in(request.user, setting) if setting.enabled else 0,
        },
    )
