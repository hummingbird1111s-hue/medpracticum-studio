"""
Staff-only admin views for verifying pending payments.

Wired from config/urls.py as:
    /admin-workspace/payments/                    → admin_pending_payments   (name='admin_pending_payments')
    /admin-workspace/payments/verify/<pk>/        → admin_verify_payment     (name='admin_verify_payment')
    /admin-workspace/payments/cancel/<pk>/        → admin_cancel_pending     (name='admin_cancel_pending')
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
from apps.accounts.models import User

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


def _fallback_status():
    """
    The status value used to mean "not subscribed / can resubmit".

    Tries the common constant names in priority order so this works
    regardless of how the model was named.
    """
    for attr in ('STATUS_INACTIVE', 'STATUS_UNSUBSCRIBED', 'STATUS_NONE', 'STATUS_UNPAID'):
        val = getattr(Subscription, attr, None)
        if val:
            return val
    # Last resort — 'inactive' matches the template's "else → Unsubscribed" branch
    return 'inactive'


@staff_member_required
def admin_pending_payments(request):
    """
    Admin subscriptions dashboard with tabbed views:
      view=pending    (default) — pending submissions + never-subscribed users
      view=subscribed            — currently active subscribers
      view=partial               — paid for both periods, between them
      view=all                   — every subscription record
    """
    view_mode = (request.GET.get('view') or 'pending').strip().lower()
    if view_mode not in ('pending', 'subscribed', 'partial', 'all'):
        view_mode = 'pending'

    # ---- Rows for the active view ----
    if view_mode == 'pending':
        # ---- Part 1: users with a pending Subscription ----
        pending_qs = (
            Subscription.objects
            .filter(status=Subscription.STATUS_PENDING)
            .select_related('user')
            .order_by('-pending_submitted_at', '-updated_at')
        )

        rows = []
        for sub in pending_qs:
            session = _get_active_session(sub.user)
            plan = sub.pending_plan or Subscription.PLAN_SINGLE
            base, discount, expected = _expected_amount_for(sub.user, plan)

            rows.append({
                'sub': sub,
                'user': sub.user,
                'session': session,
                'plan': plan,
                'plan_label': (
                    'Both Periods' if plan == Subscription.PLAN_DOUBLE
                    else 'Single Period'
                ),
                'amount': expected,
                'base_amount': base,
                'discount_amount': discount,
                'has_discount': discount > Decimal('0.00'),
                'is_expired': False,
            })

        # ---- Part 2: users with NO Subscription record at all ----
        # Exclude superusers (Django admin accounts — never students).
        # Exclude inactive accounts (no reason to nag them to subscribe).
        all_sub_user_ids = (
            Subscription.objects
            .values_list('user_id', flat=True)
        )
        orphan_qs = (
            User.objects
            .filter(is_active=True)
            .exclude(is_superuser=True)
            .exclude(id__in=all_sub_user_ids)
            .order_by('-date_joined')
        )

        for user in orphan_qs:
            rows.append({
                'sub': None,
                'user': user,
                'session': _get_active_session(user),
                'plan': None,
                'plan_label': None,
                'amount': None,
                'base_amount': Decimal('0.00'),
                'discount_amount': Decimal('0.00'),
                'has_discount': False,
                'is_expired': False,
            })

        # ---- Counts scoped to this view (sub-count breakdown) ----
        pending_only_count = pending_qs.count()
        orphan_count = orphan_qs.count()

    else:
        # ---- Original behaviour for subscribed / partial / all ----
        if view_mode == 'subscribed':
            qs = Subscription.objects.filter(status=Subscription.STATUS_SUBSCRIBED)
            order = ('-activated_at', '-updated_at')
        elif view_mode == 'partial':
            qs = Subscription.objects.filter(status=Subscription.STATUS_PARTIAL)
            order = ('-updated_at',)
        else:  # all
            qs = Subscription.objects.all()
            order = ('-updated_at',)

        qs = qs.select_related('user').order_by(*order)

        # Use a base queryset for pagination so rows are only built for the current page.
        paginator = Paginator(qs, 50)
        page = paginator.get_page(request.GET.get('page'))

        rows = []
        for sub in page.object_list:
            session = _get_active_session(sub.user)
            plan = sub.plan or Subscription.PLAN_SINGLE
            base, discount, expected = _expected_amount_for(sub.user, plan)

            if sub.status == Subscription.STATUS_PENDING:
                displayed_amount = expected
            else:
                displayed_amount = sub.last_amount_paid or Decimal('0.00')

            rows.append({
                'sub': sub,
                'user': sub.user,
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

        pending_only_count = 0
        orphan_count = 0

    # ---- Paginate the pending view (subs + orphans merged) ----
    if view_mode == 'pending':
        paginator = Paginator(rows, 50)
        page = paginator.get_page(request.GET.get('page'))
        rows = page.object_list

    # ---- Tab counts ----
    # 'pending' badge = pending subs + orphan users, so the number matches
    # what you see when you click the tab.
    pending_sub_count = Subscription.objects.filter(
        status=Subscription.STATUS_PENDING
    ).count()

    all_sub_user_ids_all = Subscription.objects.values_list('user_id', flat=True)
    total_orphans = (
        User.objects
        .filter(is_active=True)
        .exclude(is_superuser=True)
        .exclude(id__in=all_sub_user_ids_all)
        .count()
    )

    counts = {
        'pending':    pending_sub_count + total_orphans,
        'subscribed': Subscription.objects.filter(status=Subscription.STATUS_SUBSCRIBED).count(),
        'partial':    Subscription.objects.filter(status=Subscription.STATUS_PARTIAL).count(),
        'all':        Subscription.objects.count(),
    }

    return render(request, 'payments/admin_pending_payments.html', {
        'page': page,
        'rows': rows,
        'total': paginator.count if view_mode == 'pending' else paginator.count,
        'view_mode': view_mode,
        'counts': counts,
        'pending_count': pending_sub_count,
        'orphan_count': total_orphans,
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


@staff_member_required
@require_POST
def admin_cancel_pending(request, pk):
    """
    Cancel a pending payment without activating.

    The subscription falls back to "not subscribed" so the user disappears
    from the Pending tab (both as a pending sub and as an orphan — they now
    have a Subscription record with a non-pending status) and appears in
    the All tab with a grey "Unsubscribed" badge.

    They can resubmit from the subscribe page at any time.
    """
    sub = get_object_or_404(Subscription, pk=pk)

    if sub.status != Subscription.STATUS_PENDING:
        messages.warning(
            request,
            f'{sub.user.username} is not pending — nothing to cancel. '
            f'Refresh if you expected otherwise.',
        )
        return redirect('admin_pending_payments')

    username = sub.user.username
    previous_ref = sub.pending_reference or ''

    # Fall back to not-subscribed
    sub.status = _fallback_status()

    # Clear pending markers so nothing stale shows in the All tab
    if hasattr(sub, 'pending_submitted_at'):
        sub.pending_submitted_at = None
    if hasattr(sub, 'pending_reference'):
        sub.pending_reference = ''
    if hasattr(sub, 'pending_plan'):
        sub.pending_plan = ''

    sub.save()

    logger.info(
        'Admin %s cancelled pending payment for %s · was ref=%s',
        request.user.username, username, previous_ref or '—',
    )

    # Optionally notify the user so they know to resubmit if they actually paid
    try:
        from apps.notifications.models import notify
        notify(
            sub.user,
            'Your pending subscription payment was cancelled by an administrator. '
            'If you believe this was a mistake or you have already sent money, '
            'please contact support with your transaction reference.',
            kind='admin_message',
            priority='important',
            sent_by=request.user,
        )
    except Exception:
        logger.exception('Could not notify user %s of cancellation', sub.user.pk)

    messages.success(
        request,
        f'✕ Cancelled pending payment for {username}. '
        f'They can resubmit when ready.',
    )
    return redirect('admin_pending_payments')