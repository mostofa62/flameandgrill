from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils import timezone

from .groups import CUSTOMER, CUSTOMER_MANAGER
from .managers import UserManager


class User(AbstractBaseUser, PermissionsMixin):
    """Account identified by email only — this project deliberately has no usernames."""

    email = models.EmailField("email address", max_length=254, unique=True)
    full_name = models.CharField("full name", max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "user"
        verbose_name_plural = "users"
        ordering = ["email"]

    def __str__(self):
        return self.full_name or self.email

    def clean(self):
        # The address is the identity, so the uniqueness check that runs before save has to
        # see the same value that save() will store — otherwise "RAHIM@x.com" sails through
        # validation and then hits the unique index as "rahim@x.com" with a 500.
        if self.email:
            self.email = self.email.strip().lower()
        super().clean()

    def save(self, *args, **kwargs):
        # One identity per address, whatever the case it was typed in.
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split(" ", 1)[0] if self.full_name else self.email.split("@")[0]

    @property
    def is_provisional(self):
        """True for the accounts a guest order leaves behind: no password has ever been set."""
        return not self.has_usable_password()


class Customer(User):
    """Storefront sign-ups, listed on their own because the group says who they are."""

    group_name = CUSTOMER

    class Meta:
        proxy = True
        verbose_name = "customer"
        verbose_name_plural = "customers"


class CustomerManager(User):
    """Menu editors: the staff accounts carrying the customer manager group."""

    group_name = CUSTOMER_MANAGER

    class Meta:
        proxy = True
        verbose_name = "customer manager"
        verbose_name_plural = "customer managers"
