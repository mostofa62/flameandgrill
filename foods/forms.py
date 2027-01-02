from django import forms
from django.db import DatabaseError

from orders.utils import get_order_settings
from payments.utils import get_payment_settings
from users.phones import PhoneRuleMixin

from .models import Food, Order

TEXT_INPUT = forms.TextInput(attrs={"class": "input"})
TEXTAREA_INPUT = forms.Textarea(attrs={"class": "input", "rows": 3})


class CartAddForm(forms.Form):
    food = forms.ModelChoiceField(
        queryset=Food.objects.filter(is_available=True), widget=forms.HiddenInput
    )
    quantity = forms.IntegerField(
        min_value=1,
        max_value=50,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "input input-quantity", "min": 1, "max": 50}),
    )


class CheckoutForm(PhoneRuleMixin, forms.ModelForm):
    MIN_ARRIVAL_MINUTES = 10
    MAX_ARRIVAL_MINUTES = 240

    # The model keeps email blank so orders taken before it was collected stay editable, but
    # every new order leaves us a way to reach the customer besides a phone call.
    email = forms.EmailField(
        label="Email address",
        widget=forms.EmailInput(
            attrs={"class": "input", "placeholder": "you@example.com", "maxlength": "254"}
        ),
        help_text="So we can write to you if the kitchen has a question about this order.",
    )

    # Card nonce/token produced by the Square Web Payments SDK in the browser.
    square_nonce = forms.CharField(required=False, widget=forms.HiddenInput(attrs={"id": "id_square_nonce"}))

    class Meta:
        model = Order
        fields = (
            "full_name",
            "email",
            "phone",
            "fulfillment_method",
            "arrival_minutes",
            "address",
            "payment_method",
            "note",
        )
        widgets = {
            "full_name": TEXT_INPUT,
            "phone": forms.TextInput(attrs={"class": "input"}),
            "fulfillment_method": forms.RadioSelect(attrs={"class": "choice-input"}),
            "arrival_minutes": forms.NumberInput(
                attrs={"class": "input input-quantity", "min": 10, "max": 240, "placeholder": "30"}
            ),
            "address": TEXTAREA_INPUT,
            "payment_method": forms.RadioSelect(attrs={"class": "choice-input"}),
            "note": TEXTAREA_INPUT,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        enabled = {value for value, _ in Order.METHOD_CHOICES}
        try:
            settings = get_order_settings()
            configured = set(settings.enabled_fulfillment_methods)
            if configured:
                enabled = configured
        except DatabaseError:
            # Before the orders_ordersetting table exists/migrates, keep checkout usable.
            pass

        choices = [(value, label) for value, label in self.fields["fulfillment_method"].choices if value in enabled]
        if not choices:
            choices = list(Order.METHOD_CHOICES)
            enabled = {value for value, _ in choices}
        self.fields["fulfillment_method"].choices = choices
        self.enabled_fulfillment_methods = enabled
        if len(choices) == 1:
            self.fields["fulfillment_method"].initial = choices[0][0]

        # Payment methods come from the separate Payment settings singleton.
        payment_methods = [Order.CASH]
        try:
            payment_methods = get_payment_settings().available_payment_methods()
        except DatabaseError:
            # Before the payments migration runs, keep checkout usable with cash.
            pass
        enabled_payment = set(payment_methods)
        payment_choices = [
            (value, label)
            for value, label in Order.PAYMENT_CHOICES
            if value in enabled_payment
        ]
        if not payment_choices:
            # Never leave a customer with no way to pay.
            payment_choices = [(Order.CASH, dict(Order.PAYMENT_CHOICES)[Order.CASH])]
            enabled_payment = {Order.CASH}
        self.fields["payment_method"].choices = payment_choices
        self.enabled_payment_methods = enabled_payment
        if len(payment_choices) == 1:
            self.fields["payment_method"].initial = payment_choices[0][0]

    def clean_fulfillment_method(self):
        method = self.cleaned_data.get("fulfillment_method")
        enabled = getattr(self, "enabled_fulfillment_methods", {v for v, _ in Order.METHOD_CHOICES})
        if method not in enabled:
            raise forms.ValidationError("This fulfillment method is currently unavailable. Please choose another option.")
        return method

    def clean_payment_method(self):
        method = self.cleaned_data.get("payment_method")
        enabled = getattr(
            self, "enabled_payment_methods", {Order.CASH}
        )
        if method not in enabled:
            raise forms.ValidationError(
                "This payment method is currently unavailable. Please choose another option."
            )
        return method

    def clean_square_nonce(self):
        return (self.cleaned_data.get("square_nonce") or "").strip()

    def clean(self):
        cleaned = super().clean()
        method = cleaned.get("fulfillment_method")
        address = (cleaned.get("address") or "").strip()
        minutes = cleaned.get("arrival_minutes")

        if cleaned.get("payment_method") == Order.SQUARE and not cleaned.get("square_nonce"):
            self.add_error(
                "payment_method",
                "Enter your card details so we can process the Square payment.",
            )

        if method == Order.DELIVERY:
            cleaned["arrival_minutes"] = None
            if not address:
                self.add_error("address", "Add the address we should deliver to.")
        elif method in (Order.TAKEAWAY, Order.DINE_IN):
            cleaned["address"] = ""
            if not minutes:
                self.add_error(
                    "arrival_minutes",
                    "Tell us how many minutes from now you are coming.",
                )
            elif not self.MIN_ARRIVAL_MINUTES <= minutes <= self.MAX_ARRIVAL_MINUTES:
                self.add_error(
                    "arrival_minutes",
                    f"Pick a time between {self.MIN_ARRIVAL_MINUTES} minutes and "
                    f"{self.MAX_ARRIVAL_MINUTES // 60} hours.",
                )
        return cleaned
