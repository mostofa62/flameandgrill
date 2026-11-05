from django.contrib.auth.models import BaseUserManager


class UserManager(BaseUserManager):
    """Email is the only account identifier; there is no username."""

    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        email = self._email(email)
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        email = self._email(email)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        if extra.get("is_staff") is not True or extra.get("is_superuser") is not True:
            raise ValueError("A superuser must have is_staff and is_superuser set to True.")
        return self._create(email, password, **extra)

    def get_by_natural_key(self, email):
        return self.get(email__iexact=email)

    def provision(self, email, full_name="", phone=""):
        """The account a guest order leaves behind: it owns those orders but has no password.

        An unusable password is what makes it safe - nobody can sign in with it, so the
        address is held for the shopper, who claims it by setting a password from the link in
        their confirmation email. Returns None when there is no address to hold.
        """
        email = self._email(email) if email else ""
        if not email:
            return None
        user = self.filter(email=email).first()
        if user is not None:
            return user
        user = self.model(email=email, full_name=full_name, phone=phone)
        user.set_unusable_password()
        user.save(using=self._db)
        # Imported here because this module is loaded while the app registry is still being
        # built, and Group is a model.
        from .groups import make_customer

        make_customer(user)
        return user

    def _email(self, value):
        if not value:
            raise ValueError("An email address is required.")
        return self.normalize_email(value).strip().lower()

    def _create(self, email, password, **extra):
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user
