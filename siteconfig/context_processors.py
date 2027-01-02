from django.conf import settings
from django.contrib.auth import get_user_model

from foods.cart import Cart
from foods.models import Category
from .utils import get_site_settings


def cart(request):
    cart_obj = Cart(request)
    site = get_site_settings()
    User = get_user_model()
    setup_required = not User.objects.filter(is_superuser=True).exists()
    setup_token_configured = bool((getattr(settings, "ADMIN_SETUP_TOKEN", "") or "").strip())
    return {
        "cart": cart_obj,
        "cart_items": cart_obj.items,
        "cart_count": cart_obj.total_quantity,
        "site_settings": site,
        "currency": site.currency_symbol,
        "menu_categories": Category.objects.filter(is_active=True),
        "setup_required": setup_required,
        "setup_link_visible": setup_required and not setup_token_configured,
    }
