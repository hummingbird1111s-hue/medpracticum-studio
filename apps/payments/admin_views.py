"""
Staff-only admin views for verifying pending payments.

Wired from config/urls.py as:
    /admin-workspace/payments/              → admin_pending_payments  (name='admin_pending_payments')
    /admin-workspace/payments/verify/<pk>/  → admin_verify_payment    (name='admin_verify_payment')
"""
import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import (
    Subscription,
    activate_subscription,
    get_subscription,
    _get_active_referral_discount,
)

logger = logging.getLogger(__name__)


def _get_active_session(user):
    return (
        user.attachments
        .filter(is_deleted=False)
        .order_by('-start_date', '-id')
        .first()
    )


def _expected_amount_for(user, plan):
    """
    Return (base, discount, expected) for the given user+plan.
    Uses the current referral eligibility — if the user is referred and
    hasn't subscribed yet, discount=5.00. Otherwise 0.00.
    """
    base = Decimal(str(
        Subscription.PRICE_DOUBLE
        if plan == Subscription.PLAN_DOUBLE
        else Subscription.PRICE_SINGLE
    ))
    discount = _get_active_referral_discount(user)
    expected = max(base - discount, Decimal('0.00'))
    return base, discount, expected


@staff_member_required
def admin_pending_payments(request):
    """
    Admin subscriptions dashboard with tabbed views:
      view=pending    (default) — submissions awaiting verification
      view=subscribed            — currently active subscribers
      view=partial               — paid for both periods, between them
      view=all                   — every subscription record
    """
    view_mode = (request.GET.get('view') or 'pending').strip().lower()
    if view_mode not in ('pending', 'subscribed', 'partial', 'all'):
        view_mode = 'pending'

    # ---- Query per view ----
    if view_mode == 'pending':
        qs = Subscription.objects.filter(status=Subscription.STATUS_PENDING)
        order = ('-pending_submitted_at', '-updated_at')
    elif view_mode == 'subscribed':
        qs = Subscription.objects.filter(status=Subscription.STATUS_SUBSCRIBED)
        order = ('-activated_at', '-updated_at')
    elif view_mode == 'partial':
        qs = Subscription.objects.filter(status=Subscription.STATUS_PARTIAL)
        order = ('-updated_at',)
    else:  # all
        qs = Subscription.objects.all()
        order = ('-updated_at',)

    qs = qs.select_related('user').order_by(*order)

    paginator = Paginator(qs, 50)
    page = paginator.get_page(request.GET.get('page'))

    rows = []
    for sub in page.object_list:
        session = _get_active_session(sub.user)

        # Pending rows use pending_plan; activated rows use the active plan.
        plan = (
            sub.pending_plan
            if sub.status == Subscription.STATUS_PENDING
            else sub.plan
        ) or Subscription.PLAN_SINGLE

        base, discount, expected = _expected_amount_for(sub.user, plan)

        # Amount shown: expected (pending) vs actual recorded (subscribed/partial)
        if sub.status == Subscription.STATUS_PENDING:
            displayed_amount = expected
        else:
            displayed_amount = sub.last_amount_paid or Decimal('0.00')

        rows.append({
            'sub': sub,
            'session': session,
            'plan': plan,
            'plan_label': (
                'Both Periods' if plan == Subscription.PLAN_DOUBLE
                else 'Single Period'
            ),
            'amount': displayed_amount,
            'base_amount': base,
            'discount_amount': discount,
            'has_discount': discount > Decimal('0.00'),
            'is_expired': (
                sub.status == Subscription.STATUS_SUBSCRIBED
                and not sub.is_currently_active
            ),
        })

    # ---- Tab counts (global, not just current page) ----
    counts = {
        'pending':    Subscription.objects.filter(status=Subscription.STATUS_PENDING).count(),
        'subscribed': Subscription.objects.filter(status=Subscription.STATUS_SUBSCRIBED).count(),
        'partial':    Subscription.objects.filter(status=Subscription.STATUS_PARTIAL).count(),
        'all':        Subscription.objects.count(),
    }

    return render(request, 'payments/admin_pending_payments.html', {
        'page': page,
        'rows': rows,
        'total': paginator.count,
        'view_mode': view_mode,
        'counts': counts,
    })


@staff_member_required
@require_POST
def admin_verify_payment(request, pk):
    """
    Activate a pending subscription from the admin workspace.

    Accepts optional POST `amount_received` — the amount the admin actually
    saw in the MoMo SMS. If omitted, activate_subscription() auto-computes
    using the user's current referral eligibility (so referred users are
    charged ₵25/₵55, everyone else ₵30/₵60).
    """
    sub = get_object_or_404(Subscription, pk=pk)

    if sub.status != Subscription.STATUS_PENDING:
        messages.warning(
            request,
            f'{sub.user.username} is no longer pending — refresh to see current state.',
        )
        return redirect('admin_pending_payments')

    plan = sub.pending_plan or request.POST.get('plan') or Subscription.PLAN_SINGLE
    if plan not in (Subscription.PLAN_SINGLE, Subscription.PLAN_DOUBLE):
        plan = Subscription.PLAN_SINGLE

    session = _get_active_session(sub.user)
    if not session:
        messages.error(
            request,
            f'{sub.user.username} has no active attachment — expiry cannot be computed. '
            f'Ask them to start an attachment first.',
        )
        return redirect('admin_pending_payments')

    # ---- Optional amount override from the verify form ----
    amount_received_raw = (request.POST.get('amount_received') or '').strip()
    amount_paid = None
    if amount_received_raw:
        try:
            amount_paid = Decimal(amount_received_raw)
        except (ValueError, ArithmeticError):
            messages.error(
                request,
                f'Invalid amount "{amount_received_raw}". '
                f'Enter a number (e.g. 25 or 25.00).',
            )
            return redirect('admin_pending_payments')

    # ---- What we expect (for the success log line) ----
    base, discount, expected = _expected_amount_for(sub.user, plan)
    will_be_recorded = amount_paid if amount_paid is not None else expected
    discount_note = f' (₵{discount:.0f} referral discount)' if discount > 0 else ''

    try:
        activated = activate_subscription(
            user=sub.user,
            plan=plan,
            reference=sub.pending_reference,
            session=session,
            amount_paid=amount_paid,
        )

        logger.info(
            'Admin %s activated sub for %s · plan=%s · amount=₵%s%s · ref=%s',
            request.user.username, sub.user.username, plan,
            will_be_recorded, discount_note, sub.pending_reference or '—',
        )

        # Bell-notify the user so they see the change immediately
        try:
            from apps.notifications.models import notify
            expiry_label = (
                activated.expires_at.strftime('%d %b %Y')
                if activated and activated.expires_at else 'N/A'
            )
            notify(
                sub.user,
                f'✅ Subscription activated — valid until {expiry_label}',
                kind='payment_submitted',
            )
        except Exception:
            logger.exception('Could not notify user %s of activation', sub.user.pk)

        messages.success(
            request,
            f'✅ Verified {sub.user.username} — {plan} plan activated · '
            f'₵{will_be_recorded:.2f}{discount_note}.',
        )
    except Exception:
        logger.exception('Failed to activate subscription for %s', sub.user.pk)
        messages.error(
            request,
            f'Failed to activate {sub.user.username}. Check server logs.',
        )

    return redirect('admin_pending_payments')