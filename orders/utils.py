from .models import OrderSetting


def get_order_settings():
    return OrderSetting.get_solo()
