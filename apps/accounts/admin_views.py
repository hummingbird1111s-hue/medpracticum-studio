"""
Staff-only admin views: User Logs + All Users + Send Message + Mark Ambassadors
+ per-user request history.
"""
import logging
from importlib import import_module

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import FieldDoesNotExist
from django.core.paginator import Paginator
from django.db import models as django_models
from django.db.models import (
    Count, F, IntegerField, OuterRef, Q, Subquery, Sum, Value,
)
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .models import User, UserActivityLog

logger = logging.getLogger(__name__)


MESSAGE_PRESETS = [
    {'label': 'Reminder — update daily logs',
     'text': ('Reminder: please make sure your daily logs for this week are up to date. '
              'The bell icon (top-right) shows anything you may have missed.')},
    {'label': 'Welcome message',
     'text': ('Welcome to MedPracticum Studio! If you need help getting started, '
              'check the "How to use" page in the menu.')},
    {'label': 'Weekly report due',
     'text': ('This is a reminder that your weekly report is due. '
              'Please generate and submit it before the end of the day.')},
    {'label': 'Profile check',
     'text': ('Please review your profile and make sure your department, level, '
              'and contact details are correct.')},
    {'label': 'Attachment ending soon',
     'text': ('Your current attachment period is nearing its end. '
              'Please make sure all logs and workshops are complete.')},
    {'label': '🎉 Invitation — Become an Ambassador',
     'text': ('Congratulations! We would like to invite you to join our Ambassador '
              'Program. As an ambassador, you earn ₵5.00 for every person you refer '
              'who subscribes to our service. Reply to this message for more details.')},
    {'label': '✉️ Custom request',
     'text': ('We have a personal request for you. Please reply to this message so '
              'we can share the details.')},
    {'label': '🚨 Urgent — contact admin now',
     'text': ('URGENT: please contact the administrator immediately. '
              'Action is required on your account today.')},
]


VALID_REQUEST_TYPES = {'', 'ambassador', 'custom'}


COUNT_SOURCES = {
    'attachments':   ('attachments', 'attachment_set', 'attachment'),
    'notifications': ('notifications', 'sent_notifications'),
}


SORT_OPTIONS = {
    '-attachments_count', '-notifications_count', '-logs_count',
    '-presentations_total', '-reports_total',
    '-competencies_count', '-workshops_count',
}

ALLOWED_PRIORITIES = ('normal', 'important', 'urgent')


def _get_attachment_model():
    try:
        return User._meta.get_field('attachments').related_model
    except (FieldDoesNotExist, AttributeError):
        return None


AttachmentSession = _get_attachment_model()


def _attachment_user_fk():
    if AttachmentSession is None:
        return None
    for f in AttachmentSession._meta.get_fields():
        if f.is_relation and (f.many_to_one or f.one_to_one) and f.related_model is User:
            return f.name
    return None


def _zero():
    return Value(0, output_field=IntegerField())


def _has_field(model, field_name):
    try:
        field = model._meta.get_field(field_name)
        return bool(getattr(field, 'concrete', False))
    except (FieldDoesNotExist, AttributeError):
        return False


def _try_import_models(module_path, names):
    try:
        mod = import_module(module_path)
    except ImportError:
        return None
    for name in names:
        model = getattr(mod, name, None)
        if model is not None and hasattr(model, '_meta'):
            return model
    return None


def _find_fk_to_attachment(model):
    if AttachmentSession is None:
        return None
    for f in model._meta.get_fields():
        if f.is_relation and (f.many_to_one or f.one_to_one) and f.related_model is AttachmentSession:
            return f.name
    return None


def _reverse_relations():
    return {
        f.name: f
        for f in User._meta.get_fields()
        if f.auto_created and not f.concrete and (f.one_to_many or f.many_to_many)
    }


def _find_relation(key, relations):
    for candidate in COUNT_SOURCES.get(key, ()):
        if candidate in relations:
            return relations[candidate]
    return None


def _count_direct(rel):
    if rel is None:
        return _zero()
    model = rel.related_model
    fk = rel.field.name
    sub = (
        model.objects
        .filter(**{fk: OuterRef('pk')})
        .order_by()
        .values(fk)
        .annotate(_agg=Count('pk'))
        .values('_agg')
    )
    return Coalesce(Subquery(sub, output_field=IntegerField()), Value(0))


def _count_requests():
    """Count notifications that are requests (request_type != '') sent to the user.

    Mirrors the filter used in `admin_user_requests`, which powers the
    per-row history modal — so the badge count and the modal's request
    list are always consistent. Counts every request ever sent, regardless
    of accepted/rejected/pending status.
    """
    relations = _reverse_relations()
    rel = _find_relation('notifications', relations)
    if rel is None:
        return _zero()
    model = rel.related_model
    if not _has_field(model, 'request_type'):
        return _zero()
    fk = rel.field.name
    sub = (
        model.objects
        .filter(**{fk: OuterRef('pk')})
        .exclude(request_type='')
        .order_by()
        .values(fk)
        .annotate(_agg=Count('pk'))
        .values('_agg')
    )
    return Coalesce(Subquery(sub, output_field=IntegerField()), Value(0))


def _count_via_attachment(model, attachment_fk_name, *, non_empty_fields=None):
    user_fk = _attachment_user_fk()
    if not user_fk or not attachment_fk_name:
        return _zero()
    qs = model.objects.filter(**{f'{attachment_fk_name}__{user_fk}': OuterRef('pk')})
    for field_name in (non_empty_fields or ()):
        if not _has_field(model, field_name):
            continue
        field = model._meta.get_field(field_name)
        if isinstance(field, django_models.JSONField):
            qs = qs.exclude(**{f'{field_name}__isnull': True}).exclude(**{field_name: {}})
        else:
            qs = qs.exclude(**{f'{field_name}__isnull': True}).exclude(**{field_name: ''})
    sub = (
        qs.order_by()
        .values(f'{attachment_fk_name}__{user_fk}')
        .annotate(_agg=Count('pk'))
        .values('_agg')
    )
    return Coalesce(Subquery(sub, output_field=IntegerField()), Value(0))


def _count_logs():
    DailyLog = _try_import_models('apps.logs.models', ('DailyLog', 'LogEntry', 'Log'))
    if DailyLog is None:
        return _zero()
    return _count_via_attachment(DailyLog, _find_fk_to_attachment(DailyLog))


def _count_workshops():
    Workshop = _try_import_models('apps.logs.models', ('Workshop',))
    if Workshop is None:
        return _zero()
    return _count_via_attachment(Workshop, _find_fk_to_attachment(Workshop))


def _count_competencies():
    Competency = _try_import_models(
        'apps.logs.models',
        ('AttachmentCompetency', 'Competency', 'CompetencyArea', 'AttachmentCompetencyArea'),
    )
    if Competency is None:
        return _zero()
    fk = _find_fk_to_attachment(Competency)
    if not fk:
        return _zero()
    return _count_via_attachment(Competency, fk)


def _count_reports_generated():
    Gen = _try_import_models('apps.reports.models', ('GeneratedReport',))
    if Gen is None:
        return _zero()
    fk = _find_fk_to_attachment(Gen)
    return _count_via_attachment(Gen, fk, non_empty_fields=('content',))


def _count_presentations_generated():
    Gen = _try_import_models('apps.reports.models', ('GeneratedReport',))
    if Gen is None:
        return _zero()
    fk = _find_fk_to_attachment(Gen)
    return _count_via_attachment(Gen, fk, non_empty_fields=('pptx_content',))


def _sum_regenerations(counter_field):
    Gen = _try_import_models('apps.reports.models', ('GeneratedReport',))
    if Gen is None or not _has_field(Gen, counter_field):
        return _zero()
    user_fk = _attachment_user_fk()
    if not user_fk:
        return _zero()
    fk = _find_fk_to_attachment(Gen)
    if not fk:
        return _zero()
    sub = (
        Gen.objects
        .filter(**{f'{fk}__{user_fk}': OuterRef('pk')})
        .order_by()
        .values(f'{fk}__{user_fk}')
        .annotate(_agg=Sum(counter_field))
        .values('_agg')
    )
    return Coalesce(Subquery(sub, output_field=IntegerField()), Value(0))


def _annotate_counts(qs):
    relations = _reverse_relations()
    return qs.annotate(
        attachments_count=_count_direct(_find_relation('attachments', relations)),
        notifications_count=_count_direct(_find_relation('notifications', relations)),
        requests_count=_count_requests(),
        logs_count=_count_logs(),
        presentations_generated=_count_presentations_generated(),
        presentations_regenerated=_sum_regenerations('pptx_regeneration_count'),
        reports_generated=_count_reports_generated(),
        reports_regenerated=_sum_regenerations('regeneration_count'),
        competencies_count=_count_competencies(),
        workshops_count=_count_workshops(),
    ).annotate(
        presentations_total=F('presentations_generated') + F('presentations_regenerated'),
        reports_total=F('reports_generated') + F('reports_regenerated'),
    )


# ──────────────────────────────────────────────────────────────────────
# Views
# ──────────────────────────────────────────────────────────────────────
@staff_member_required
def admin_user_logs(request):
    qs = UserActivityLog.objects.select_related('user').order_by('-created_at')

    action = request.GET.get('action', '').strip()
    if action:
        qs = qs.filter(action=action)

    user_q = request.GET.get('user', '').strip()
    if user_q:
        qs = qs.filter(
            Q(user__username__icontains=user_q)
            | Q(user__email__icontains=user_q)
            | Q(user__first_name__icontains=user_q)
            | Q(user__last_name__icontains=user_q)
            | Q(username_attempted__icontains=user_q)
        )

    paginator = Paginator(qs, 100)
    page = paginator.get_page(request.GET.get('page'))

    return render(request, 'accounts/admin_user_logs.html', {
        'page': page,
        'logs': page.object_list,
        'action_choices': UserActivityLog.ACTION_CHOICES,
        'current_action': action,
        'user_query': user_q,
        'total': paginator.count,
    })


@staff_member_required
def admin_all_users(request):
    qs = _annotate_counts(User.objects.all())

    dept = request.GET.get('department', '').strip()
    if dept:
        qs = qs.filter(department=dept)

    role = request.GET.get('role', '').strip()
    if role == 'staff':
        qs = qs.filter(is_staff=True)
    elif role == 'active':
        qs = qs.filter(is_active=True)
    elif role == 'inactive':
        qs = qs.filter(is_active=False)

    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(username__icontains=q)
            | Q(email__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(index_number__icontains=q)
        )

    sort = request.GET.get('sort', '').strip()
    if sort in SORT_OPTIONS:
        qs = qs.order_by(sort, 'username')
    else:
        sort = ''
        qs = qs.order_by('username')

    paginator = Paginator(qs, 100)
    page = paginator.get_page(request.GET.get('page'))

    return render(request, 'accounts/admin_all_users.html', {
        'page': page,
        'users': page.object_list,
        'total': paginator.count,
        'current_department': dept,
        'current_role': role,
        'current_sort': sort,
        'q': q,
        'departments': User.DEPARTMENT_CHOICES,
        'message_presets': MESSAGE_PRESETS,
    })


@staff_member_required
@require_POST
def admin_send_message(request):
    from apps.notifications.models import notify

    user_ids = request.POST.getlist('user_ids')
    message_text = (request.POST.get('message') or '').strip()

    priority = (request.POST.get('priority') or 'normal').strip().lower()
    if priority not in ALLOWED_PRIORITIES:
        priority = 'normal'

    request_type = (request.POST.get('request_type') or '').strip().lower()
    if request_type not in VALID_REQUEST_TYPES:
        request_type = ''

    if not user_ids:
        messages.error(request, 'No users were selected.')
        return redirect('admin_all_users')

    if not message_text:
        messages.error(request, 'Message cannot be empty.')
        return redirect('admin_all_users')

    if len(message_text) > 1000:
        message_text = message_text[:1000]

    if request_type == 'ambassador':
        kind = 'ambassador_request'
    elif request_type == 'custom':
        kind = 'custom_request'
    else:
        kind = {
            'normal': 'admin_message',
            'important': 'admin_important',
            'urgent': 'admin_urgent',
        }[priority]

    recipients = User.objects.filter(id__in=user_ids, is_active=True)

    sent = 0
    failed = 0
    for user in recipients:
        try:
            notify(
                user, message_text,
                kind=kind, sent_by=request.user,
                priority=priority, request_type=request_type,
            )
            sent += 1
        except Exception:
            logger.exception('Failed to send admin message to %s', user.username)
            failed += 1

    if request_type:
        label = 'Ambassador request' if request_type == 'ambassador' else 'Custom request'
    else:
        label = {'normal': 'Message', 'important': 'Important message', 'urgent': 'URGENT message'}[priority]

    if sent == 0:
        messages.error(request, 'No messages were sent (no active users matched the selection).')
    elif failed:
        messages.warning(
            request,
            f'{label} delivered to {sent} user(s). {failed} failed — check server logs.',
        )
    else:
        messages.success(
            request,
            f'{label} delivered to {sent} user{"s" if sent != 1 else ""}.',
        )

    return redirect('admin_all_users')


@staff_member_required
@require_POST
def admin_mark_ambassadors(request):
    from apps.ambassadors.services import mark_as_ambassador
    from apps.notifications.models import notify

    user_ids = request.POST.getlist('user_ids')
    if not user_ids:
        messages.error(request, 'No users selected.')
        return redirect('admin_all_users')

    created = 0
    already = 0
    bad = 0

    for uid in user_ids:
        user = User.objects.filter(pk=uid).first()
        if not user:
            bad += 1
            continue

        try:
            amb, was_created = mark_as_ambassador(user, created_by=request.user)
        except Exception:
            logger.exception('Failed to mark %s as ambassador', user.pk)
            bad += 1
            continue

        if was_created:
            created += 1
            try:
                notify(
                    user,
                    f"🎉 You are now an Ambassador! Your referral code is "
                    f"{amb.referral_code}. Visit the Referrals page to see "
                    f"your earnings and share your code with others.",
                    kind='ambassador_promoted',
                )
            except Exception:
                logger.exception('Ambassador notification failed for %s', user.pk)
        else:
            already += 1

    if created:
        msg = f'Marked {created} user{"s" if created != 1 else ""} as ambassador.'
        if already:
            msg += f' {already} were already ambassadors.'
        if bad:
            msg += f' {bad} could not be processed.'
        messages.success(request, msg)
    elif already:
        messages.info(
            request,
            f'All {already} selected user{"s" if already != 1 else ""} were already ambassadors.',
        )
    else:
        messages.warning(request, 'No valid users were selected.')

    return redirect('admin_all_users')


@staff_member_required
def admin_user_requests(request, user_id):
    """
    JSON: request history for a single user. Powers the per-row modal
    on the All Users page.
    """
    target = User.objects.filter(pk=user_id).first()
    if target is None:
        return JsonResponse({'ok': False, 'error': 'Not found'}, status=404)

    qs = (
        target.notifications
        .exclude(request_type='')
        .select_related('sent_by')
        .order_by('-created_at')[:100]
    )

    items = [{
        'id': n.id,
        'message': n.message,
        'icon': n.icon,
        'request_type': n.request_type,
        'request_type_label': n.get_request_type_display(),
        'action_status': n.action_status,
        'action_status_label': n.get_action_status_display(),
        'action_taken_at_display': (
            n.action_taken_at.strftime('%d %b %Y, %H:%M')
            if n.action_taken_at else ''
        ),
        'response_note': n.response_note,
        'created_at_display': n.created_at_display,
        'sent_by': n.sent_by.get_username() if n.sent_by else '—',
    } for n in qs]

    return JsonResponse({
        'ok': True,
        'username': target.get_username(),
        'requests': items,
    })