from decimal import Decimal

from django.conf import settings
from django.db import models


class Ambassador(models.Model):
    PROVIDER_CHOICES = [
        ('mtn', 'MTN Mobile Money'),
        ('vodafone', 'Vodafone Cash'),
        ('airteltigo', 'AirtelTigo Money'),
        ('other', 'Other'),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='ambassador_profile',
    )
    referral_code = models.CharField(max_length=16, unique=True, db_index=True)
    is_active = models.BooleanField(default=True)

    # MoMo payout details (ambassador fills these on their referral page)
    momo_number = models.CharField(max_length=32, blank=True)
    momo_name = models.CharField(max_length=120, blank=True)
    momo_provider = models.CharField(
        max_length=16, blank=True, choices=PROVIDER_CHOICES,
    )

    # Balances (denormalized for fast admin listing)
    total_earnings = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0.00'),
    )
    total_paid_out = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0.00'),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.get_username()} ({self.referral_code})'

    @property
    def pending_payout(self):
        return (self.total_earnings or Decimal('0')) - (self.total_paid_out or Decimal('0'))

    @property
    def has_momo_details(self):
        return bool(self.momo_number and self.momo_name)


class Referral(models.Model):
    ambassador = models.ForeignKey(
        Ambassador, on_delete=models.CASCADE, related_name='referrals',
    )
    referred_user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='referral_record',
    )
    referral_code_used = models.CharField(max_length=16)
    created_at = models.DateTimeField(auto_now_add=True)

    is_subscribed = models.BooleanField(default=False)
    first_subscribed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.referred_user.get_username()} → {self.ambassador.referral_code}'


class AmbassadorEarning(models.Model):
    ambassador = models.ForeignKey(
        Ambassador, on_delete=models.CASCADE, related_name='earnings',
    )
    referral = models.ForeignKey(
        Referral, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='earnings',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=32)   # 'referral_subscription' | 'manual_bonus' | ...
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.ambassador.referral_code}: +{self.amount} ({self.reason})'


class AmbassadorPayout(models.Model):
    STATUS = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('cancelled', 'Cancelled'),
    ]

    ambassador = models.ForeignKey(
        Ambassador, on_delete=models.CASCADE, related_name='payouts',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=16, choices=STATUS, default='pending')

    # Snapshots — preserve MoMo details at time of payout
    momo_number_snapshot = models.CharField(max_length=32, blank=True)
    momo_name_snapshot = models.CharField(max_length=120, blank=True)
    momo_provider_snapshot = models.CharField(max_length=16, blank=True)

    requested_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
    )
    note = models.TextField(blank=True)

    class Meta:
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.ambassador.referral_code}: ₵{self.amount} ({self.status})'