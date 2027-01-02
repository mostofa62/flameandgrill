from django.contrib import messages
from django.contrib.auth.models import Group
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import User


def _role_redirect(role):
    return redirect("admin:users_customer_changelist" if role == "customer" else "admin:users_customermanager_changelist")


@require_POST
def toggle_user_active(request, pk, role):
    if not request.user.is_staff:
        raise Http404()
    user = get_object_or_404(User, pk=pk)
    if role == "customer":
        if not user.groups.filter(name="customer").exists():
            raise Http404()
    elif role == "manager":
        if not user.groups.filter(name="customer manager").exists():
            raise Http404()
    else:
        raise Http404()

    # Prevent locking yourself out from staff actions accidentally.
    if user == request.user and user.is_active:
        messages.error(request, "You cannot suspend your own account.")
        return _role_redirect(role)

    user.is_active = not user.is_active
    user.save(update_fields=["is_active"])
    messages.success(request, f"{'Activated' if user.is_active else 'Suspended'} {user.email}.")
    return _role_redirect(role)


@require_POST
def delete_user(request, pk, role):
    if not request.user.is_staff:
        raise Http404()
    user = get_object_or_404(User, pk=pk)
    if role == "customer":
        if not user.groups.filter(name="customer").exists():
            raise Http404()
    elif role == "manager":
        if not user.groups.filter(name="customer manager").exists():
            raise Http404()
    else:
        raise Http404()

    if user == request.user:
        messages.error(request, "You cannot delete your own account.")
        return _role_redirect(role)
    if user.is_superuser:
        messages.error(request, "Superuser accounts cannot be deleted from this list.")
        return _role_redirect(role)

    email = user.email
    user.delete()
    messages.success(request, f"Deleted {email}.")
    return _role_redirect(role)
