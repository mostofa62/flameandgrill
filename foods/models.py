import uuid

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from solo.models import SingletonModel


class SiteSetting(SingletonModel):
    """One-row site configuration edited from the admin: name, tagline, currency and the
    batch sizes the customer can pick on the My orders page."""

    BDT = "BDT"
    AUD = "AUD"
    CURRENCY_SYMBOLS = {BDT: "৳", AUD: "$"}
    CURRENCY_CHOICES = [(BDT, "Bangladeshi taka (৳)"), (AUD, "Australian dollar ($)")]

    # A dropped column is one more import than this file needs, and a customer's history is a
    # lookup by user - so the only ceiling worth stating is on the page size itself.
    MAX_PAGE_SIZE = 200

    site_name = models.CharField(max_length=120, default="Flame & Grill Smokehouse")
    tagline = models.CharField(
        max_length=200,
        default="Charcoal-grilled favourites, delivered while they're still sizzling.",
    )
    opening_hours = models.CharField(max_length=120, default="11:00 – 23:00 daily")
    currency = models.CharField(
        max_length=3,
        choices=CURRENCY_CHOICES,
        default=BDT,
        help_text="Sets the price symbol and which country's mobile numbers the storefront accepts.",
    )
    order_page_sizes = models.CharField(
        max_length=40,
        default="10, 25, 50",
        verbose_name="orders per page",
        help_text="The choices offered on the My orders page, comma-separated: 10, 25, 50.",
    )
    order_page_default_size = models.PositiveIntegerField(
        default=10,
        verbose_name="default orders per page",
        help_text="What a fresh My orders page shows. Has to be one of the choices above.",
    )

    class Meta:
        verbose_name = "site setting"
        verbose_name_plural = "site settings"

    def __str__(self):
        return self.site_name

    @property
    def currency_symbol(self):
        return self.CURRENCY_SYMBOLS.get(self.currency, self.CURRENCY_SYMBOLS[self.BDT])

    def parsed_page_sizes(self):
        """The typed list as clean integers: sorted, deduped, nothing silly left in it.

        Spaces, a stray comma, `25 10` typed in the wrong order or a `999999` are all things a
        person editing one text box will do, and none of them should reach the storefront.
        """
        sizes = []
        for part in self.order_page_sizes.replace(";", ",").split(","):
            try:
                size = int(part)
            except ValueError:
                continue
            if 1 <= size <= self.MAX_PAGE_SIZE and size not in sizes:
                sizes.append(size)
        return sorted(sizes)

    @property
    def page_sizes(self):
        # An emptied box still has to leave the page with a dropdown, so fall back rather than 500.
        return self.parsed_page_sizes() or [10]

    @property
    def default_page_size(self):
        sizes = self.page_sizes
        return self.order_page_default_size if self.order_page_default_size in sizes else sizes[0]

    def clean(self):
        errors = {}
        sizes = self.parsed_page_sizes()
        if not sizes:
            errors["order_page_sizes"] = "List at least one batch size, for example: 10, 25, 50."
        elif self.order_page_default_size not in sizes:
            errors["order_page_default_size"] = "Use one of the choices above: " + ", ".join(
                str(size) for size in sizes
            ) + "."
        if errors:
            raise ValidationError(errors)



class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="categories/", blank=True, null=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("foods:category_detail", args=[self.slug])

    @property
    def image_url(self):
        return self.image.url if self.image else None


class Food(models.Model):
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="foods")
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=170, unique=True, blank=True)
    description = models.TextField(blank=True)
    serving_note = models.CharField(
        max_length=200,
        blank=True,
        help_text="Short note shown with the dish, e.g. 'Naan, Salad & Sauce Included'.",
    )
    price = models.DecimalField(max_digits=8, decimal_places=2)
    image = models.ImageField(upload_to="foods/", blank=True, null=True)
    prep_time_minutes = models.PositiveIntegerField(default=20)
    is_available = models.BooleanField(default=True)
    is_popular = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category__sort_order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(f"{self.name}-{self.category_id}")
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("foods:food_detail", args=[self.slug])

    @property
    def image_url(self):
        """The full-size photo: an ImageKit CDN URL, or the local media URL on disk."""
        return self.image.url if self.image else None

    def _transformed_image_url(self, width):
        """ImageKit-resized URL at ``width``, falling back to the original when the
        active storage backend (local disk) cannot transform."""
        if not self.image:
            return None
        transformed_url = getattr(self.image.storage, "transformed_url", None)
        if transformed_url is not None:
            return transformed_url(self.image.name, width=width)
        return self.image.url

    @property
    def thumbnail_url(self):
        """Small copy for the admin list and cart/order thumbnails (200px)."""
        return self._transformed_image_url(width=200)

    @property
    def card_image_url(self):
        """Menu-card copy (800px) — phone photos are far bigger than a card needs."""
        return self._transformed_image_url(width=800)

    @property
    def detail_image_url(self):
        """Dish-page copy (1600px) — large enough to fill the page, not the original."""
        return self._transformed_image_url(width=1600)


class Order(models.Model):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    PREPARING = "preparing"
    DELIVERING = "delivering"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (CONFIRMED, "Confirmed"),
        (PREPARING, "Preparing"),
        (DELIVERING, "Delivering"),
        (DELIVERED, "Delivered"),
        (CANCELLED, "Cancelled"),
    ]

    DELIVERY = "delivery"
    TAKEAWAY = "takeaway"
    DINE_IN = "dine_in"
    METHOD_CHOICES = [
        (DELIVERY, "Delivery"),
        (TAKEAWAY, "Takeaway"),
        (DINE_IN, "Dine-in"),
    ]
    CASH = "cash"
    PAYMENT_CHOICES = [
        (CASH, "Cash"),
    ]

    # What the customer is shown as the steps of their order; a cancelled order never gets here.
    PROGRESS_STEPS = [
        (PENDING, "Order placed"),
        (CONFIRMED, "Kitchen confirmed"),
        (PREPARING, "On the grill"),
        (DELIVERING, "On its way"),
        (DELIVERED, "Delivered"),
    ]

    reference = models.CharField(max_length=16, unique=True, blank=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    full_name = models.CharField(max_length=120)
    email = models.EmailField("email address", max_length=254, blank=True)
    phone = models.CharField(max_length=30)
    fulfillment_method = models.CharField(
        max_length=10, choices=METHOD_CHOICES, default=DELIVERY
    )
    arrival_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Arriving in (minutes)",
        help_text="How soon you are coming for takeaway or a table.",
    )
    address = models.TextField(blank=True)
    payment_method = models.CharField(
        max_length=10, choices=PAYMENT_CHOICES, default=CASH
    )
    note = models.TextField(blank=True, verbose_name="Notes for the kitchen")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Order {self.reference}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = uuid.uuid4().hex[:8].upper()
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("foods:order_detail", args=[self.reference])

    @property
    def is_delivery(self):
        return self.fulfillment_method == self.DELIVERY

    @property
    def needs_arrival_time(self):
        return self.fulfillment_method in (self.TAKEAWAY, self.DINE_IN)

    @property
    def scheduled_arrival(self):
        """When the guest expects to be here, for the kitchen's countdown."""
        if self.arrival_minutes is None:
            return None
        return timezone.localtime(self.created_at + timedelta(minutes=self.arrival_minutes))

    @property
    def subtotal(self):
        return sum((item.line_total for item in self.items.all()), Decimal("0.00"))

    @property
    def progress(self):
        """The steps as the customer should see them: done, current, or still to come."""
        if self.status == self.CANCELLED:
            return []
        reached = next(
            (index for index, (value, _) in enumerate(self.PROGRESS_STEPS) if value == self.status),
            0,
        )
        return [
            {
                "label": label,
                "state": "current" if index == reached else "done" if index < reached else "upcoming",
            }
            for index, (_, label) in enumerate(self.PROGRESS_STEPS)
        ]

    @property
    def total_quantity(self):
        return sum(item.quantity for item in self.items.all())


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    food = models.ForeignKey(Food, on_delete=models.PROTECT, related_name="order_items")
    food_name = models.CharField(max_length=150, editable=False)
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2, editable=False)

    def save(self, *args, **kwargs):
        if self.food_id and not self.food_name:
            self.food_name = self.food.name
            self.unit_price = self.food.price
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.quantity} x {self.food_name}"

    @property
    def line_total(self):
        return (self.unit_price * self.quantity).quantize(Decimal("0.01"))
