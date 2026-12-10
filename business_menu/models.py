from __future__ import annotations

import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from django.db.models.functions import Lower, Trim


class BusinessAdmin(models.Model):
    """
    Restaurant/cafe admins registered manually by super admin
    """
    auth_user = models.OneToOneField(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="business_menu_admin",
        help_text="Linked auth user for API authentication (do not edit manually unless needed)",
    )
    phone = models.CharField(max_length=32, unique=True, db_index=True, help_text="Admin phone number")
    name = models.CharField(max_length=200, help_text="Admin name")
    email = models.EmailField(help_text="Unique account email")
    email_verified = models.BooleanField(default=False)
    email_code_hash = models.CharField(max_length=128, blank=True)
    email_code_expires_at = models.DateTimeField(null=True, blank=True)
    email_code_sent_at = models.DateTimeField(null=True, blank=True)
    email_code_attempts = models.PositiveSmallIntegerField(default=0)
    email_send_window = models.DateTimeField(null=True, blank=True)
    email_send_count = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True, help_text="Active/Inactive status")
    payment_status = models.CharField(
        max_length=20,
        choices=[
            ('trial', 'Trial'),
            ('unpaid', 'Unpaid'),
            ('paid', 'Paid'),
        ],
        default='trial',
        help_text="trial=12-day free; unpaid=trial ended, subscribe to continue; paid=subscribed"
    )
    trial_ends_at = models.DateTimeField(
        null=True, blank=True,
        help_text="End of 12-day free trial (set on signup)"
    )
    subscription_ends_at = models.DateTimeField(
        null=True, blank=True,
        help_text="End of current paid subscription period"
    )
    stripe_customer_id = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Stripe Customer ID for platform subscription payments"
    )
    stripe_account_id = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Stripe Connect account ID (for receiving customer payments)"
    )
    subscription_provider = models.CharField(
        max_length=32,
        blank=True,
        db_index=True,
        help_text="Provider for the active subscription entitlement (stripe, apple, google, manual)",
    )
    subscription_product_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Store product or Stripe price ID for the current subscription",
    )
    subscription_environment = models.CharField(
        max_length=32,
        blank=True,
        help_text="Provider environment for the current subscription (Sandbox, Production, etc.)",
    )
    subscription_original_transaction_id = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        help_text="Original store transaction ID for receipt/notification reconciliation",
    )
    subscription_transaction_id = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        help_text="Latest verified store transaction ID",
    )
    subscription_account_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="Stable account token supplied to app stores for purchase ownership binding",
    )
    subscription_access_blocked = models.BooleanField(
        default=False,
        help_text="Explicit service-access block set by a superuser; provider records remain unchanged.",
    )
    subscription_access_blocked_at = models.DateTimeField(null=True, blank=True, editable=False)
    subscription_access_blocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    subscription_access_block_reason = models.TextField(blank=True, editable=False)
    subscription_last_admin_action_id = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name="created_business_admins",
        help_text="Super admin user who created this admin"
    )

    class Meta:
        verbose_name = "Business Menu Admin"
        verbose_name_plural = "Business Menu Admins"
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(Lower("email"), name="uniq_businessadmin_email_ci"),
            models.CheckConstraint(
                condition=models.Q(email=Lower(Trim("email"))) & ~models.Q(email=""),
                name="businessadmin_email_canonical_nonempty",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} | {self.email} | {self.phone} | #{self.pk or 'new'}"

    def clean(self):
        super().clean()
        from .identity import normalize_business_email, normalize_business_phone

        self.email = normalize_business_email(self.email)
        self.phone = normalize_business_phone(self.phone)

    def save(self, *args, **kwargs):
        from .identity import normalize_business_email, normalize_business_phone

        self.email = normalize_business_email(self.email)
        self.phone = normalize_business_phone(self.phone)
        return super().save(*args, **kwargs)


class ProviderSubscription(models.Model):
    class Provider(models.TextChoices):
        APPLE = "apple", "Apple App Store"
        STRIPE = "stripe", "Stripe"
        GOOGLE = "google", "Google Play"
        MANUAL = "manual", "Manual"
        LEGACY = "legacy", "Legacy"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        TRIALING = "trialing", "Store trial"
        GRACE_PERIOD = "grace_period", "Grace period"
        CANCELED = "canceled", "Canceled at period end"
        EXPIRED = "expired", "Expired"
        REVOKED = "revoked", "Revoked"
        UNPAID = "unpaid", "Unpaid"
        UNKNOWN = "unknown", "Unknown"

    class VerificationSource(models.TextChoices):
        PROVIDER = "provider", "Verified by provider"
        MANUAL = "manual", "Manual grant"
        LEGACY = "legacy", "Legacy import"

    account = models.ForeignKey(
        BusinessAdmin,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="provider_subscriptions",
    )
    provider = models.CharField(max_length=16, choices=Provider.choices, db_index=True)
    environment = models.CharField(max_length=32, db_index=True)
    external_id = models.CharField(max_length=255)
    latest_transaction_id = models.CharField(max_length=255, blank=True)
    provider_customer_id = models.CharField(max_length=255, blank=True, db_index=True)
    product_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.UNKNOWN, db_index=True)
    current_period_end = models.DateTimeField(null=True, blank=True, db_index=True)
    will_renew = models.BooleanField(null=True, blank=True)
    verification_source = models.CharField(
        max_length=16,
        choices=VerificationSource.choices,
        default=VerificationSource.LEGACY,
    )
    needs_reconciliation = models.BooleanField(default=False, db_index=True)
    last_event_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider", "environment", "external_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "environment", "external_id"],
                name="uniq_provider_env_external_subscription",
            ),
            models.UniqueConstraint(
                fields=["provider", "environment", "latest_transaction_id"],
                condition=~models.Q(latest_transaction_id=""),
                name="uniq_provider_env_latest_transaction",
            ),
        ]

    def __str__(self):
        return f"{self.provider}/{self.environment} for admin {self.account_id}"


class ProviderEvent(models.Model):
    subscription = models.ForeignKey(
        ProviderSubscription,
        on_delete=models.CASCADE,
        related_name="events",
    )
    provider = models.CharField(max_length=16, choices=ProviderSubscription.Provider.choices)
    environment = models.CharField(max_length=32)
    external_event_id = models.CharField(max_length=255)
    event_type = models.CharField(max_length=64, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(auto_now_add=True)
    state_applied = models.BooleanField(default=True)

    class Meta:
        ordering = ["-processed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "environment", "external_event_id"],
                name="uniq_provider_env_external_event",
            ),
        ]

    def __str__(self):
        return f"{self.provider}/{self.environment}:{self.event_type}"


class RetainedFinancialRecord(models.Model):
    """Accounting allowlist only; deliberately no account or restaurant relation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=16)
    data = models.JSONField()
    retained_at = models.DateTimeField(auto_now_add=True)


class AccountMediaDeletion(models.Model):
    """Durable media cleanup queue, also retried by purge_account_media."""

    backend = models.CharField(max_length=16)
    name = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class SignupByIP(models.Model):
    """One signup per IP to limit abuse when there is no OTP/email verification."""
    ip_address = models.CharField(max_length=45, unique=True, db_index=True, help_text="Client IP at signup")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Signup by IP"
        verbose_name_plural = "Signups by IP"
        ordering = ["-created_at"]

    def __str__(self):
        return self.ip_address


class PendingEmailVerification(models.Model):
    """Temporary store for signup data until user verifies email with 6-digit code."""
    email = models.EmailField(db_index=True)
    code = models.CharField(max_length=6)  # 6-digit verification code
    signup_data = models.JSONField(help_text="Validated signup form data (temporary, deleted after verify)")
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Pending email verification"
        verbose_name_plural = "Pending email verifications"
        ordering = ["-created_at"]


def validate_iana_timezone(value):
    if not value:
        return
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValidationError("Enter a valid IANA timezone, for example Europe/Berlin.") from exc


class Restaurant(models.Model):
    """
    Restaurant or cafe managed by admin
    Each admin can only manage one restaurant (one phone number = one restaurant)
    """
    admin = models.OneToOneField(
        BusinessAdmin, 
        on_delete=models.CASCADE, 
        related_name="restaurant",
        help_text="Admin of this restaurant (one admin = one restaurant)"
    )
    name = models.CharField(max_length=200, help_text="Restaurant/cafe name")
    description = models.TextField(blank=True, help_text="Restaurant description")
    address = models.TextField(blank=True, help_text="Restaurant address")
    phone = models.CharField(max_length=32, blank=True, help_text="Restaurant phone number")
    country = models.CharField(max_length=100, blank=True, help_text="Country")
    city = models.CharField(max_length=100, blank=True, help_text="City")
    timezone = models.CharField(
        max_length=64,
        blank=True,
        validators=[validate_iana_timezone],
        help_text="IANA timezone used only for reservations, for example Europe/Berlin.",
    )
    postal_code = models.CharField(max_length=20, blank=True, help_text="Postal / ZIP code")
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="WGS84 latitude [-90, 90]",
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="WGS84 longitude [-180, 180]",
    )
    public_slug = models.SlugField(
        max_length=120,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        help_text="Optional public URL segment for /m/<slug>/ (e.g. my-bistro)",
    )
    google_place_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Google Places place_id when chosen from autocomplete",
    )
    restaurant_type = models.CharField(
        max_length=50,
        blank=True,
        default="restaurant",
        help_text="Venue type label for the app (e.g. restaurant, cafe)",
    )
    email = models.EmailField(blank=True, help_text="Public contact email for this restaurant")
    whatsapp = models.CharField(max_length=32, blank=True, help_text="WhatsApp number")
    website = models.URLField(blank=True, max_length=500, help_text="Website URL")
    logo = models.ImageField(upload_to="restaurants/logos/", blank=True, null=True, help_text="Logo image file")
    gallery = models.JSONField(default=list, blank=True, help_text="List of absolute image URLs for gallery")
    cover_image_index = models.PositiveIntegerField(default=0, help_text="Index into gallery for cover/banner")
    working_hours = models.JSONField(
        default=dict,
        blank=True,
        help_text='Per-day hours, e.g. {"monday": {"enabled": true, "open": "09:00", "close": "22:00"}, ...}',
    )
    closed_today = models.BooleanField(default=False, help_text="Manually marked closed for today")
    is_active = models.BooleanField(default=True, help_text="Active/Inactive status")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Restaurant"
        verbose_name_plural = "Restaurants"
        ordering = ['-created_at']
    
    def __str__(self) -> str:
        return f"{self.name} - {self.admin.name}"

    @property
    def display_name(self):
        from django.utils.translation import gettext
        return self.name or gettext("Restaurant")

    @property
    def google_maps_url(self) -> str:
        """Shareable Google Maps link for current coordinates (no API calls)."""
        if self.latitude is not None and self.longitude is not None:
            return f"https://www.google.com/maps?q={self.latitude},{self.longitude}"
        return ""

    @property
    def has_map_location(self) -> bool:
        return self.latitude is not None and self.longitude is not None


class MenuItem(models.Model):
    """
    Restaurant menu items
    """
    restaurant = models.ForeignKey(
        Restaurant, 
        on_delete=models.CASCADE, 
        related_name="menu_items",
        help_text="Related restaurant"
    )
    category = models.ForeignKey(
        'Category',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="menu_items",
        help_text="Menu item category"
    )
    name = models.CharField(max_length=200, help_text="Menu item name")
    description = models.TextField(blank=True, help_text="Item description")
    price = models.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        help_text="Price in currency unit (e.g., EUR)"
    )
    stock = models.CharField(
        max_length=50,
        blank=True,
        help_text="Stock status (e.g., 'Available', 'Out of stock', or quantity)"
    )
    allergens = models.JSONField(
        default=list,
        blank=True,
        help_text="EU allergen codes A–N declared for this item (empty list = none)"
    )
    is_available = models.BooleanField(default=True, help_text="Is this item available?")
    order = models.PositiveIntegerField(default=0, help_text="Display order in menu")
    serial = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Serial number for menu item (optional)"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Menu Item"
        verbose_name_plural = "Menu Items"
        ordering = ['order', 'name']
        indexes = [
            # Important: keep this name stable to avoid migrations trying to rename it (SQLite deploy issues)
            models.Index(fields=['restaurant', 'is_available'], name='business_me_restaur_idx'),
        ]
    
    def __str__(self) -> str:
        return f"{self.name} - {self.restaurant.name}"


class CloudinaryImage(models.Model):
    """
    مدل برای ذخیره اطلاعات تصاویر در Cloudinary با UUID
    """
    owner = models.ForeignKey(
        BusinessAdmin, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="uploaded_images",
    )
    uuid = models.UUIDField(
        unique=True, 
        db_index=True, 
        default=uuid.uuid4,
        editable=False,
        help_text="UUID یکتا برای تصویر"
    )
    cloudinary_public_id = models.CharField(
        max_length=255, 
        unique=True, 
        db_index=True,
        help_text="Public ID در Cloudinary"
    )
    cloudinary_url = models.URLField(
        max_length=500,
        help_text="URL کامل تصویر در Cloudinary"
    )
    secure_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="URL امن تصویر در Cloudinary (HTTPS)"
    )
    format = models.CharField(
        max_length=10,
        blank=True,
        help_text="فرمت تصویر (jpg, png, etc.)"
    )
    width = models.PositiveIntegerField(
        null=True, 
        blank=True,
        help_text="عرض تصویر"
    )
    height = models.PositiveIntegerField(
        null=True, 
        blank=True,
        help_text="ارتفاع تصویر"
    )
    bytes_size = models.PositiveIntegerField(
        null=True, 
        blank=True,
        help_text="حجم فایل به بایت"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Cloudinary Image"
        verbose_name_plural = "Cloudinary Images"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['uuid']),
            models.Index(fields=['cloudinary_public_id']),
        ]
    
    def __str__(self) -> str:
        return f"Image {str(self.uuid)[:8]}"
    
    def get_url(self, secure=True):
        """Return image URL: prefer stored secure_url/cloudinary_url (always HTTPS), else build from public_id."""
        from django.conf import settings
        raw = (self.secure_url or self.cloudinary_url or "").strip()
        if raw and (raw.startswith("http://") or raw.startswith("https://")):
            if secure and raw.startswith("http://"):
                return raw.replace("http://", "https://", 1)
            return raw
        cloud_name = getattr(settings, "CLOUDINARY_CLOUD_NAME", None) or ""
        if cloud_name and self.cloudinary_public_id:
            ext = (self.format or "jpg").strip().lower() or "jpg"
            if not self.cloudinary_public_id.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
                public_part = f"{self.cloudinary_public_id}.{ext}"
            else:
                public_part = self.cloudinary_public_id
            return f"https://res.cloudinary.com/{cloud_name}/image/upload/{public_part}"
        return self.secure_url or self.cloudinary_url or ""


class MenuItemImage(models.Model):
    """
    Menu item images - اکنون از UUID برای امنیت بیشتر استفاده می‌کند
    """
    menu_item = models.ForeignKey(
        MenuItem, 
        on_delete=models.CASCADE, 
        related_name="images",
        help_text="Related menu item"
    )
    # نگه داشتن image برای سازگاری با کدهای قدیمی
    image = models.ImageField(
        upload_to="business_menu/items/", 
        help_text="Menu item image (legacy)",
        null=True,
        blank=True
    )
    # استفاده از UUID برای امنیت بیشتر
    cloudinary_image = models.ForeignKey(
        CloudinaryImage,
        on_delete=models.CASCADE,
        related_name="menu_item_images",
        null=True,
        blank=True,
        help_text="تصویر در Cloudinary با UUID"
    )
    order = models.PositiveIntegerField(default=0, help_text="Image display order")
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Menu Item Image"
        verbose_name_plural = "Menu Item Images"
        ordering = ['order', 'created_at']
    
    def __str__(self) -> str:
        return f"Image {self.menu_item.name}"
    
    def get_image_url(self, request=None, secure=True):
        """بازگرداندن URL تصویر (اولویت با Cloudinary)"""
        if self.cloudinary_image:
            return self.cloudinary_image.get_url(secure=secure)
        elif self.image:
            if request:
                return request.build_absolute_uri(self.image.url)
            return self.image.url
        return None


class Category(models.Model):
    """
    Menu categories for organizing menu items
    """
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="categories",
        help_text="Related restaurant"
    )
    name = models.CharField(max_length=200, help_text="Category name")
    order = models.PositiveIntegerField(default=0, help_text="Display order")
    is_active = models.BooleanField(default=True, help_text="Is this category active?")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        ordering = ['order', 'name']
        unique_together = ('restaurant', 'name')
    
    def __str__(self) -> str:
        return f"{self.name} - {self.restaurant.name}"


class MenuSet(models.Model):
    """
    Menu sets/groups for organizing menu items
    """
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="menu_sets",
        help_text="Related restaurant"
    )
    name = models.CharField(max_length=200, help_text="Menu set name")
    description = models.TextField(blank=True, help_text="Menu set description")
    order = models.PositiveIntegerField(default=0, help_text="Display order")
    is_active = models.BooleanField(default=True, help_text="Is this menu set active?")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Menu Set"
        verbose_name_plural = "Menu Sets"
        ordering = ['order', 'name']
        unique_together = ('restaurant', 'name')
    
    def __str__(self) -> str:
        return f"{self.name} - {self.restaurant.name}"


class Package(models.Model):
    """
    Package/Deal containing multiple menu items with special pricing
    """
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="packages",
        help_text="Related restaurant"
    )
    name = models.CharField(max_length=200, help_text="Package name")
    description = models.TextField(blank=True, help_text="Package description")
    package_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Package price (discounted price)"
    )
    image = models.ImageField(
        upload_to='packages/',
        blank=True,
        null=True,
        help_text="Package image"
    )
    is_active = models.BooleanField(default=True, help_text="Is this package active?")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Package"
        verbose_name_plural = "Packages"
        ordering = ['-created_at']
    
    def __str__(self) -> str:
        return f"{self.name} - {self.restaurant.name}"
    
    def calculate_original_price(self):
        """محاسبه قیمت اصلی از مجموع قیمت آیتم‌ها"""
        total = 0
        for package_item in self.package_items.all():
            if package_item.menu_item and package_item.menu_item.price:
                total += package_item.menu_item.price * package_item.quantity
        return total
    
    def calculate_discount_percent(self):
        """محاسبه درصد تخفیف"""
        original_price = self.calculate_original_price()
        if original_price > 0:
            discount = original_price - self.package_price
            return round((discount / original_price) * 100, 2)
        return 0
    
    @property
    def original_price(self):
        """قیمت اصلی (property)"""
        return self.calculate_original_price()
    
    @property
    def discount_percent(self):
        """درصد تخفیف (property)"""
        return self.calculate_discount_percent()


class PackageItem(models.Model):
    """
    Menu items included in a package with quantity
    """
    package = models.ForeignKey(
        Package,
        on_delete=models.CASCADE,
        related_name="package_items",
        help_text="Related package"
    )
    menu_item = models.ForeignKey(
        'MenuItem',
        on_delete=models.CASCADE,
        related_name="package_items",
        help_text="Menu item in package"
    )
    quantity = models.PositiveIntegerField(default=1, help_text="Quantity of this item in package")
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Package Item"
        verbose_name_plural = "Package Items"
        unique_together = ('package', 'menu_item')
    
    def __str__(self) -> str:
        return f"{self.package.name} - {self.menu_item.name} x{self.quantity}"


class MenuTheme(models.Model):
    """
    Theme for the public web menu page (selected from the app settings screen)
    """
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, db_index=True)
    # Store static path (served by WhiteNoise / collectstatic)
    preview_static_path = models.CharField(
        max_length=255,
        blank=True,
        help_text="Static path for theme preview image (e.g. business_menu/themes/previews/classic.svg)",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Menu Theme"
        verbose_name_plural = "Menu Themes"
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name


class RestaurantSettings(models.Model):
    """
    Per-restaurant display settings for the public menu page
    """
    restaurant = models.OneToOneField(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="settings",
    )
    menu_theme = models.ForeignKey(
        MenuTheme,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="restaurant_settings",
    )
    show_prices = models.BooleanField(default=True)
    show_images = models.BooleanField(default=True)
    show_descriptions = models.BooleanField(default=True)
    show_serial = models.BooleanField(default=False, help_text="Show serial numbers in menu display")
    # سرویس و پرداخت — بعداً از اپ ادمین/API پر می‌شود
    has_delivery = models.BooleanField(
        default=False,
        help_text="آیا سفارش آنلاین با دلیوری فعال است؟ تا ادمین از اپ فعال نکرده باشد به کاربر نمایش داده نمی‌شود.",
    )
    allow_payment_cash = models.BooleanField(default=True, help_text="پرداخت نقدی مجاز")
    allow_payment_online = models.BooleanField(default=True, help_text="پرداخت آنلاین (کارت/استریپ) مجاز")
    # Opening hours: display text and optional JSON for validation. JSON: [{"day": 0, "open": "09:00", "close": "22:00"}, ...] day 0=Monday, 6=Sunday
    opening_hours = models.TextField(blank=True, help_text="Display text e.g. Mon–Fri 9:00–22:00")
    opening_hours_json = models.JSONField(default=list, blank=True, help_text="List of {day, open, close} for order validation; empty = no restriction")
    # Reservation: enabled by owner from app; capacity per day and per reservation
    reservation_enabled = models.BooleanField(
        default=False,
        help_text="If True, reservation tab and reservation page are shown to customers.",
    )
    total_tables = models.PositiveIntegerField(
        default=10,
        help_text="Max number of reservations per day (when full, no more slots for that day).",
    )
    max_guests_per_reservation = models.PositiveIntegerField(
        default=10,
        help_text="Max guests allowed per single reservation.",
    )
    # Online ordering settings (keys are kept identical to app payload keys)
    enabled = models.BooleanField(default=True)
    min_order_amount = models.DecimalField(max_digits=10, decimal_places=2, default=15.00)
    estimated_delivery_time = models.CharField(max_length=50, default="30-45", blank=True)
    delivery_enabled = models.BooleanField(default=True)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, default=3.50)
    free_delivery_above = models.DecimalField(max_digits=10, decimal_places=2, default=30.00)
    delivery_radius_km = models.DecimalField(max_digits=10, decimal_places=2, default=5)
    delivery_zones = models.JSONField(default=list, blank=True)
    delivery_hours_same_as_working = models.BooleanField(default=True)
    delivery_hours_start = models.CharField(max_length=5, default="11:00", blank=True)
    delivery_hours_end = models.CharField(max_length=5, default="22:00", blank=True)
    pickup_enabled = models.BooleanField(default=True)
    pickup_preparation_time = models.CharField(max_length=50, default="15-20", blank=True)
    online_payment_enabled = models.BooleanField(default=True)
    payment_gateway = models.CharField(
        max_length=20,
        choices=[
            ("stripe", "Only Stripe"),
            ("paypal", "Only PayPal"),
            ("both", "Stripe + PayPal"),
            ("none", "No online payment"),
        ],
        default="stripe",
    )
    stripe_publishable_key = models.CharField(max_length=255, blank=True, default="")
    stripe_secret_key = models.CharField(max_length=255, blank=True, default="")
    paypal_client_id = models.CharField(max_length=255, blank=True, default="")
    paypal_client_secret = models.CharField(max_length=255, blank=True, default="")
    card_payment_enabled = models.BooleanField(default=False)
    cash_payment_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Restaurant Settings"
        verbose_name_plural = "Restaurant Settings"

    def __str__(self) -> str:
        return f"Settings - {self.restaurant.name}"


class ReservationSettings(models.Model):
    """
    Reservation settings per restaurant.
    Field names intentionally match app payload keys.
    """
    restaurant = models.OneToOneField(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="reservation_settings",
    )
    enabled = models.BooleanField(default=True)
    closed_today = models.BooleanField(default=False)
    max_guests_per_reservation = models.PositiveIntegerField(default=8)
    advance_booking_days = models.PositiveIntegerField(default=14)
    schedule = models.JSONField(default=dict, blank=True)
    reservation_duration = models.PositiveIntegerField(default=60)
    buffer_minutes = models.PositiveIntegerField(default=15)
    blocked_dates = models.JSONField(default=list, blank=True)
    tables = models.JSONField(default=list, blank=True)
    floor_plan_image = models.ImageField(
        upload_to="restaurants/floorplans/",
        blank=True,
        null=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Reservation Settings"
        verbose_name_plural = "Reservation Settings"

    def __str__(self) -> str:
        return f"Reservation Settings - {self.restaurant.name}"


class Reservation(models.Model):
    """Reservation request: date, time, guests; optional order details when from cart."""
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="reservations")
    request_id = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        help_text="Optional client idempotency key for safe reservation retries.",
    )
    payment_setup_failed = models.BooleanField(
        default=False,
        help_text="True only when initial Stripe setup failed and this request may be retried safely.",
    )
    requested_date = models.DateField(help_text="Requested reservation date")
    requested_time = models.CharField(max_length=10, blank=True, help_text="e.g. 19:00 or 19:30")
    requested_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Timezone-aware start instant; date/time fields remain for API compatibility.",
    )
    occupies_until = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Timezone-aware end of reservation duration plus buffer.",
    )
    guests_count = models.PositiveIntegerField(default=1, help_text="Number of people")
    table = models.JSONField(
        default=dict,
        blank=True,
        help_text="Validated snapshot of the selected table from ReservationSettings.tables.",
    )
    customer_name = models.CharField(max_length=200)
    customer_phone = models.CharField(max_length=32, blank=True)
    customer_email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    # When reservation is from cart: optional linked order and/or order details for owner
    order = models.ForeignKey(
        "Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reservation",
        help_text="Linked order when reservation was submitted with menu items (from cart).",
    )
    order_details_json = models.JSONField(
        default=list,
        blank=True,
        help_text="Cart items (name, price, quantity) when reservation includes food order.",
    )
    payment_method = models.CharField(
        max_length=20,
        choices=[("cash", "Cash"), ("online", "Online")],
        default="cash",
        help_text="Cash or online; if online and cancelled, refund is issued.",
    )
    stripe_payment_intent_id = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        help_text="Set when customer pays online; used for refund on cancel.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Reservation"
        verbose_name_plural = "Reservations"
        ordering = ["requested_date", "requested_time"]

    def __str__(self):
        return f"{self.restaurant.name} – {self.requested_date} – {self.customer_name}"


class MenuQRCode(models.Model):
    """
    Menu QR code for each restaurant
    """
    restaurant = models.OneToOneField(
        Restaurant, 
        on_delete=models.CASCADE, 
        related_name="menu_qrcode",
        help_text="Related restaurant"
    )
    token = models.CharField(max_length=64, unique=True, db_index=True, help_text="Unique token for QR code")
    menu_url = models.URLField(blank=True, null=True, help_text="Menu URL stored in database")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    @staticmethod
    def generate_token() -> str:
        """Generate unique token for QR code"""
        return uuid.uuid4().hex
    
    def save(self, *args, **kwargs):
        if not self.token:
            self.token = self.generate_token()
        super().save(*args, **kwargs)
    
    class Meta:
        verbose_name = "Menu QR Code"
        verbose_name_plural = "Menu QR Codes"
    
    def __str__(self) -> str:
        return f"Menu QR {self.restaurant.name} - {self.token[:8]}"


class Customer(models.Model):
    """
    مشتریان (از Stripe / سفارش‌ها) - برای CRM
    بعداً با Stripe پر می‌شود
    """
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="customers",
        help_text="رستوران مرتبط",
    )
    business_admin = models.ForeignKey(
        BusinessAdmin,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="customers",
        db_index=True,
        help_text="Business owner/admin for this customer",
    )
    email = models.EmailField(blank=True, db_index=True)
    phone = models.CharField(max_length=32, blank=True, db_index=True)
    first_name = models.CharField(max_length=120, blank=True)
    last_name = models.CharField(max_length=120, blank=True)
    name = models.CharField(max_length=200, blank=True)
    address = models.TextField(blank=True)
    source = models.CharField(max_length=32, default="online_order", db_index=True)
    stripe_customer_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    last_order = models.ForeignKey(
        "Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    last_order_at = models.DateTimeField(null=True, blank=True, db_index=True)
    orders_count = models.PositiveIntegerField(default=0)
    total_spent = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Customer"
        verbose_name_plural = "Customers"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["restaurant", "phone"]),
            models.Index(fields=["business_admin", "phone"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["restaurant", "phone"],
                condition=~models.Q(phone=""),
                name="uniq_customer_phone_per_restaurant",
            ),
        ]

    def __str__(self):
        return f"{self.name or self.email or self.phone or '—'} ({self.restaurant.name})"


class Courier(models.Model):
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="couriers",
    )
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=32)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Courier"
        verbose_name_plural = "Couriers"
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.name} ({self.restaurant.name})"


class Order(models.Model):
    """
    سفارش هر رستوران/کافه — بعداً از Stripe یا اپ پر می‌شود
    """
    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار"
        PAID = "paid", "پرداخت شده"
        PREPARING = "preparing", "در حال آماده‌سازی"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"
        COMPLETED = "completed", "تکمیل شده"
        CANCELLED = "cancelled", "لغو شده"
        REFUNDED = "refunded", "مسترد شده"

    class ServiceType(models.TextChoices):
        DINE_IN = "dine_in", "در رستوران"
        PICKUP = "pickup", "پیک‌آپ"
        DELIVERY = "delivery", "سفارش آنلاین با دلیوری"

    class PaymentMethod(models.TextChoices):
        CASH = "cash", "نقد"
        ONLINE = "online", "آنلاین (کارت/استریپ)"

    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="orders",
        help_text="رستوران",
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
        help_text="مشتری (اختیاری)",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="مبلغ کل",
    )
    currency = models.CharField(max_length=3, default="EUR")
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    stripe_order_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    items_json = models.JSONField(default=dict, blank=True, help_text="آیتم‌های سفارش (JSON)")
    notes = models.TextField(blank=True)
    courier = models.ForeignKey(
        Courier,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    cancellation_reason = models.CharField(max_length=200, null=True, blank=True)
    # نوع سرویس و پرداخت
    service_type = models.CharField(
        max_length=20,
        choices=ServiceType.choices,
        default=ServiceType.DINE_IN,
        db_index=True,
        help_text="نوع سفارش: در رستوران، پیک‌آپ، یا دلیوری",
    )
    table_number = models.CharField(
        max_length=32,
        blank=True,
        help_text="شماره میز (فقط برای Dine In)",
    )
    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
        db_index=True,
        help_text="نقد یا آنلاین",
    )
    session_key = models.CharField(
        max_length=40,
        blank=True,
        db_index=True,
        help_text="کلید سشن مرورگر برای لیست سفارشات همین کاربر",
    )
    scheduled_for = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="When the order is scheduled for (future date/time); null = order now.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Order"
        verbose_name_plural = "Orders"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Order #{self.id} — {self.restaurant.name} — {self.get_status_display()}"


class Payment(models.Model):
    """
    پرداخت‌ها — وضعیت از Stripe
    """
    class Status(models.TextChoices):
        PENDING = "pending", "در انتظار"
        SUCCEEDED = "succeeded", "موفق"
        FAILED = "failed", "ناموفق"
        CANCELLED = "cancelled", "لغو شده"
        REFUNDED = "refunded", "مسترد شده"

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="payments",
        null=True,
        blank=True,
        help_text="سفارش مرتبط (اختیاری)",
    )
    restaurant = models.ForeignKey(
        Restaurant,
        on_delete=models.CASCADE,
        related_name="payments",
        help_text="رستوران",
    )
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    stripe_charge_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    stripe_refund_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    refund_status = models.CharField(max_length=50, blank=True, default="")
    refund_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="EUR")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Payment"
        verbose_name_plural = "Payments"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Payment #{self.id} — {self.restaurant.name} — {self.get_status_display()}"


class AppSignupRateLimit(models.Model):
    """Shared fixed-window counters; identities are keyed hashes, never raw PII."""
    key = models.CharField(max_length=128, primary_key=True)
    started_at = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)
