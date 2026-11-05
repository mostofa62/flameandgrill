from django.contrib import messages
from django.contrib.auth import login
from django.shortcuts import redirect, render

from foods.models import SiteSetting

from .forms import RegisterForm
from .groups import make_customer


def register(request):
    if request.user.is_authenticated:
        return redirect("foods:home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        make_customer(user)
        login(request, user)
        messages.success(
            request, f"Welcome to {SiteSetting.get_solo().site_name}, {user.get_short_name()}!"
        )
        return redirect("foods:home")
    return render(request, "registration/register.html", {"form": form})
