import logging

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Notification, notify

logger = logging.getLogger(__name__)


def _serialize(n):
    return {
        'id': n.id,
        'message': n.message,
        'icon': n.icon,
        'is_read': n.is_read,
        'priority': n.priority,
        'created_at_display': n.created_at_display,
        'request_type': n.request_type,
        'request_type_label': n.get_request_type_display() if n.is_request else '',
        'action_status': n.action_status,
        'action_taken_at_display': (
            n.action_taken_at.strftime('%d %b %Y, %H:%M')
            if n.action_taken_at else ''
        ),
        'response_note': n.response_note,
        'is_request': n.is_request,
        'is_actionable': n.is_actionable,
    }


@login_required
def list_notifications(request):
    recent = list(request.user.notifications.all()[:50])
    seen_ids = {n.id for n in recent}

    # Unacknowledged urgent alerts are always surfaced
    pending_urgent = request.user.notifications.filter(
        priority=Notification.PRIORITY_URGENT, is_read=False,
    ).exclude(id__in=seen_ids)

    # Unanswered requests are always surfaced
    pending_requests = request.user.notifications.filter(
        request_type__gt='', action_status=Notification.ACTION_PENDING,
    ).exclude(id__in=seen_ids)

    items = list(pending_urgent) + list(pending_requests) + recent

    return JsonResponse({
        'notifications': [_serialize(n) for n in items],
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
def count_notifications(request):
    return JsonResponse({
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
@require_POST
def mark_read(request, pk):
    n = Notification.objects.filter(user=request.user, id=pk).first()
    if n is None:
        return JsonResponse({'ok': False, 'error': 'Not found'}, status=404)

    if not n.is_read:
        n.is_read = True
        if n.priority == Notification.PRIORITY_URGENT and n.acknowledged_at is None:
            n.acknowledged_at = timezone.now()
        n.save(update_fields=['is_read', 'acknowledged_at'])

    return JsonResponse({
        'ok': True,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
@require_POST
def delete_notification(request, pk):
    # An unanswered request can't be deleted — user must respond first
    deleted_count, _ = (
        Notification.objects
        .filter(user=request.user, id=pk)
        .exclude(priority=Notification.PRIORITY_URGENT, is_read=False)
        .exclude(request_type__gt='', action_status=Notification.ACTION_PENDING)
        .delete()
    )
    return JsonResponse({
        'ok': True,
        'deleted': deleted_count > 0,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
@require_POST
def clear_all(request):
    # Same rules: unacknowledged urgent alerts + unanswered requests survive
    request.user.notifications.exclude(
        priority=Notification.PRIORITY_URGENT, is_read=False,
    ).exclude(
        request_type__gt='', action_status=Notification.ACTION_PENDING,
    ).delete()
    return JsonResponse({
        'ok': True,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
@require_POST
def respond_to_request(request, pk):
    """Accept or reject a request-type notification."""
    n = Notification.objects.filter(user=request.user, id=pk).first()
    if n is None:
        return JsonResponse({'ok': False, 'error': 'Not found'}, status=404)
    if not n.is_request:
        return JsonResponse({'ok': False, 'error': 'Not a request'}, status=400)
    if n.action_status != Notification.ACTION_PENDING:
        return JsonResponse({'ok': False, 'error': 'Already responded'}, status=400)

    action = (request.POST.get('action') or '').strip().lower()
    if action not in ('accept', 'reject'):
        return JsonResponse({'ok': False, 'error': 'Invalid action'}, status=400)

    note = (request.POST.get('note') or '').strip()[:500]

    n.action_status = (
        Notification.ACTION_ACCEPTED if action == 'accept'
        else Notification.ACTION_REJECTED
    )
    n.action_taken_at = timezone.now()
    n.is_read = True
    n.response_note = note
    n.save(update_fields=['action_status', 'action_taken_at', 'is_read', 'response_note'])

    follow_up_message = ''
    try:
        if n.request_type == Notification.REQUEST_AMBASSADOR and action == 'accept':
            from apps.ambassadors.services import mark_as_ambassador
            amb, _was_created = mark_as_ambassador(request.user, created_by=n.sent_by)
            follow_up_message = (
                f'You are now an Ambassador! Your referral code is {amb.referral_code}.'
            )
            notify(
                request.user,
                f"🎉 Welcome to the Ambassador Program! Your referral code is "
                f"{amb.referral_code}. Visit the Referrals page to see your earnings "
                f"and share your code.",
                kind='ambassador_promoted',
            )
        elif action == 'accept':
            follow_up_message = 'Your acceptance has been recorded.'
        else:
            follow_up_message = 'Your response has been recorded.'

        # Notify the admin who sent the request
        if n.sent_by and n.sent_by.is_staff:
            verb = 'accepted' if action == 'accept' else 'declined'
            req_label = (
                'ambassador invitation' if n.request_type == Notification.REQUEST_AMBASSADOR
                else 'custom request'
            )
            notify(
                n.sent_by,
                f"{request.user.get_username()} {verb} the {req_label}."
                + (f' Note: {note}' if note else ''),
                kind='admin_message',
            )
    except Exception:
        logger.exception('Request follow-up failed for notification %s', pk)

    return JsonResponse({
        'ok': True,
        'action_status': n.action_status,
        'action_taken_at_display': n.action_taken_at.strftime('%d %b %Y, %H:%M'),
        'follow_up_message': follow_up_message,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })