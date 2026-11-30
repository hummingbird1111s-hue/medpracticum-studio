from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .forms import MomoDetailsForm
from .models import Ambassador, AmbassadorPayout


@login_required
def referrals(request):
    """Ambassador referral dashboard — code, referrals, MoMo, payouts."""
    if not hasattr(request.user, 'ambassador_profile'):
        messages.error(request, 'Only ambassadors can access the referrals page.')
        return redirect('dashboard')

    amb = request.user.ambassador_profile

    if request.method == 'POST':
        form = MomoDetailsForm(request.POST, instance=amb)
        if form.is_valid():
            form.save()
            messages.success(request, 'Your payout details have been saved.')
            return redirect('referrals')
    else:
        form = MomoDetailsForm(instance=amb)

    referred = amb.referrals.select_related('referred_user').order_by('-created_at')
    payouts = amb.payouts.all()[:20]

    return render(request, 'ambassadors/referrals.html', {
        'ambassador': amb,
        'form': form,
        'referred': referred,
        'referred_count': referred.count(),
        'subscribed_count': referred.filter(is_subscribed=True).count(),
        'payouts': payouts,
        'payout_count': amb.payouts.count(),
    })


@login_required
def admin_ambassadors(request):
    """Staff view: all ambassadors with referral lists, balances, payout history."""
    if not request.user.is_staff:
        messages.error(request, 'Staff only.')
        return redirect('dashboard')

    ambassadors = (
        Ambassador.objects
        .select_related('user', 'created_by')
        .prefetch_related('referrals__referred_user', 'payouts')
        .order_by('-created_at')
    )

    rows = []
    for a in ambassadors:
        referrals = list(a.referrals.all())
        payouts = list(a.payouts.all())
        rows.append({
            'ambassador': a,
            'referrals': referrals,
            'referral_count': len(referrals),
            'subscribed_count': sum(1 for r in referrals if r.is_subscribed),
            'payouts': payouts,
            'payout_count': len(payouts),
        })

    return render(request, 'ambassadors/admin_ambassadors.html', {
        'rows': rows,
        'total_count': ambassadors.count(),
    })


@login_required
@require_POST
def admin_pay_ambassador(request, ambassador_id):
    """Staff records a manual MoMo payout as sent."""
    if not request.user.is_staff:
        messages.error(request, 'Staff only.')
        return redirect('dashboard')

    amb = get_object_or_404(Ambassador, pk=ambassador_id)
    pending = amb.pending_payout

    if pending <= 0:
        messages.error(request, f'{amb.user.get_username()} has no pending payout to settle.')
        return redirect('admin_ambassadors')

    raw_amount = (request.POST.get('amount') or '').strip()
    try:
        amount = Decimal(raw_amount) if raw_amount else pending
    except (InvalidOperation, ValueError):
        messages.error(request, 'Invalid payout amount.')
        return redirect('admin_ambassadors')

    if amount <= 0 or amount > pending:
        messages.error(request, f'Amount must be between ₵0.01 and ₵{pending:.2f}.')
        return redirect('admin_ambassadors')

    note = (request.POST.get('note') or '').strip()[:400]
    reference = (request.POST.get('reference') or '').strip()[:100]
    combined_note = note
    if reference:
        combined_note = f'{combined_note} | Ref: {reference}'.strip(' |')

    with transaction.atomic():
        AmbassadorPayout.objects.create(
            ambassador=amb,
            amount=amount,
            status='paid',
            momo_number_snapshot=amb.momo_number,
            momo_name_snapshot=amb.momo_name,
            momo_provider_snapshot=amb.momo_provider,
            paid_at=timezone.now(),
            paid_by=request.user,
            note=combined_note,
        )
        amb.total_paid_out = (amb.total_paid_out or Decimal('0')) + amount
        amb.save(update_fields=['total_paid_out'])

    try:
        from apps.notifications.models import notify
        notify(
            amb.user,
            f'💵 Payout sent: ₵{amount:.2f} has been sent to your MoMo'
            f'{f" ({amb.momo_number})" if amb.momo_number else ""}.'
            f'{f" Reference: {reference}." if reference else ""}',
            kind='ambassador_payout',
        )
    except Exception:
        pass

    amb.refresh_from_db()
    messages.success(
        request,
        f'Payout of ₵{amount:.2f} recorded for {amb.user.get_username()}. '
        f'New pending balance: ₵{amb.pending_payout:.2f}.',
    )
    return redirect('admin_ambassadors')


@require_GET
def verify_referral_code(request):
    """
    Public AJAX endpoint used by the registration form to give live
    feedback while the user types their ambassador code.

    Returns JSON:
      { valid: true,  username: '...', display_name: '...' }
      { valid: false, reason: 'empty' | 'not_found' }
    """
    code = (request.GET.get('code') or '').strip().upper()
    if not code:
        return JsonResponse({'valid': False, 'reason': 'empty'})

    try:
        amb = Ambassador.objects.select_related('user').get(
            referral_code__iexact=code, is_active=True,
        )
    except Ambassador.DoesNotExist:
        return JsonResponse({'valid': False, 'reason': 'not_found'})

    display = amb.user.get_full_name() or amb.user.get_username()
    return JsonResponse({
        'valid': True,
        'username': amb.user.get_username(),
        'display_name': display,
    })