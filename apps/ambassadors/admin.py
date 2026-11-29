from django.contrib import admin

from .models import Ambassador, AmbassadorEarning, AmbassadorPayout, Referral


@admin.register(Ambassador)
class AmbassadorAdmin(admin.ModelAdmin):
    list_display = (
        'referral_code', 'user', 'is_active',
        'total_earnings', 'total_paid_out', 'pending_payout_display',
        'has_momo_details', 'created_at',
    )
    list_filter = ('is_active', 'momo_provider')
    search_fields = ('referral_code', 'user__username', 'user__email', 'momo_number')
    readonly_fields = ('referral_code', 'created_at', 'total_earnings', 'total_paid_out')

    def pending_payout_display(self, obj):
        return f'₵{obj.pending_payout:.2f}'
    pending_payout_display.short_description = 'Pending'


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ('referred_user', 'ambassador', 'is_subscribed', 'created_at')
    list_filter = ('is_subscribed',)
    search_fields = ('ambassador__referral_code', 'referred_user__username')


@admin.register(AmbassadorEarning)
class EarningAdmin(admin.ModelAdmin):
    list_display = ('ambassador', 'amount', 'reason', 'created_at')
    list_filter = ('reason',)


@admin.register(AmbassadorPayout)
class PayoutAdmin(admin.ModelAdmin):
    list_display = ('ambassador', 'amount', 'status', 'requested_at', 'paid_at')
    list_filter = ('status',)