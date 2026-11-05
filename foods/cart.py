from decimal import Decimal

from .models import Food

CART_SESSION_KEY = "food_cart"
MAX_QUANTITY = 50


class Cart:
    """Session-backed shopping cart holding {food id: quantity}."""

    def __init__(self, request):
        self.session = request.session
        self.cart = self.session.get(CART_SESSION_KEY, {})
        self._items = None

    def __bool__(self):
        return bool(self.items)

    def __len__(self):
        return len(self.items)

    @property
    def items(self):
        if self._items is not None:
            return self._items
        if not self.cart:
            self._items = []
            return self._items
        cart_ids = set(self.cart)
        foods = Food.objects.filter(pk__in=cart_ids, is_available=True)
        lines = [
            {
                "food": food,
                "quantity": self.cart[str(food.pk)],
                "line_total": food.price * self.cart[str(food.pk)],
            }
            for food in foods
        ]
        sold_out_ids = cart_ids ^ {str(food.pk) for food in foods}
        if sold_out_ids:
            for food_id in sold_out_ids:
                self.cart.pop(food_id, None)
            self._save()
        self._items = lines
        return lines

    @property
    def total_quantity(self):
        return sum(line["quantity"] for line in self.items)

    @property
    def subtotal(self):
        return sum((line["line_total"] for line in self.items), Decimal("0.00"))

    def quantity_for(self, food_id):
        return int(self.cart.get(str(food_id), 0))

    def add(self, food, quantity=1):
        food_id = str(food.pk)
        wanted = self.cart.get(food_id, 0) + int(quantity)
        self.cart[food_id] = max(1, min(wanted, MAX_QUANTITY))
        self._save()

    def set_quantity(self, food_id, quantity):
        food_id = str(food_id)
        quantity = max(0, min(int(quantity), MAX_QUANTITY))
        if quantity == 0:
            self.cart.pop(food_id, None)
        elif Food.objects.filter(pk=food_id, is_available=True).exists():
            self.cart[food_id] = quantity
        self._save()

    def remove(self, food_id):
        self.cart.pop(str(food_id), None)
        self._save()

    def clear(self):
        self.cart = {}
        self._save()

    def _save(self):
        self._items = None
        if self.cart:
            self.session[CART_SESSION_KEY] = self.cart
        else:
            self.session.pop(CART_SESSION_KEY, None)
        self.session.modified = True
