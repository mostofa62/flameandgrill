from .cart import Cart
from .models import Category, SiteSetting


def cart(request):
    cart_obj = Cart(request)
    site = SiteSetting.get_solo()
    return {
        "cart": cart_obj,
        "cart_items": cart_obj.items,
        "cart_count": cart_obj.total_quantity,
        "site_settings": site,
        "currency": site.currency_symbol,
        "menu_categories": Category.objects.filter(is_active=True),
    }
