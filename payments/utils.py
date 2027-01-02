from .models import PaymentSetting


def get_payment_settings():
    return PaymentSetting.get_solo()
