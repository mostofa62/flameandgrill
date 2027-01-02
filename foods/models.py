import uuid

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify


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
    serving_note = models.CharField(max_length=200, blank=True, help_text="Optional note shown with the dish (e.g. includes/sauce note).")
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
        """Menu-card copy (800px)."""
        return self._transformed_image_url(width=800)

    @property
    def detail_image_url(self):
        """Dish-page copy (1600px)."""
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
    SQUARE = "square"
    PAYMENT_CHOICES = [
        (CASH, "Cash"),
        (SQUARE, "Card (Square)"),
    ]

    PAYMENT_UNPAID = "unpaid"
    PAYMENT_PAID = "paid"
    PAYMENT_FAILED = "failed"
    PAYMENT_REFUNDED = "refunded"
    PAYMENT_STATUS_CHOICES = [
        (PAYMENT_UNPAID, "Unpaid"),
        (PAYMENT_PAID, "Paid"),
        (PAYMENT_FAILED, "Failed"),
        (PAYMENT_REFUNDED, "Refunded"),
    ]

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
    fulfillment_method = models.CharField(max_length=10, choices=METHOD_CHOICES, default=DELIVERY)
    arrival_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Arriving in (minutes)",
        help_text="How soon you are coming for takeaway or a table.",
    )
    address = models.TextField(blank=True)
    payment_method = models.CharField(max_length=10, choices=PAYMENT_CHOICES, default=CASH)
    payment_status = models.CharField(
        max_length=12, choices=PAYMENT_STATUS_CHOICES, default=PAYMENT_UNPAID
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
