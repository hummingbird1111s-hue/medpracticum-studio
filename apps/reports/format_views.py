import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.payments.gating import subscription_gate

from . import user_format as uf
from .models import UserFormat

logger = logging.getLogger(__name__)


def _back(request, kind):
    name = 'report_options' if kind == 'report' else 'pptx_options'
    attachment = request.POST.get('attachment_id', '')
    query = f'?attachment_id={attachment}' if attachment.isdigit() else ''
    return redirect(reverse(name) + query)


def _posted_sections(post):
    rows = []
    count = post.get('count', '0')
    for i in range(min(int(count) if count.isdigit() else 0, uf.MAX_SECTIONS)):
        if post.get(f'delete_{i}'):
            continue
        order = post.get(f'order_{i}', '')
        rows.append((int(order) if order.isdigit() else i + 1, i, {
            'key': post.get(f'key_{i}'), 'title': post.get(f'title_{i}'),
            'guidance': post.get(f'guidance_{i}'), 'on': bool(post.get(f'on_{i}')),
        }))
    items = [row for _, _, row in sorted(rows, key=lambda r: r[:2])]
    if post.get('new_title', '').strip():
        items.append({'key': 'new', 'title': post['new_title'],
                      'guidance': post.get('new_guidance'), 'on': True})
    return items


@login_required
@require_POST
def format_settings(request, kind):
    if kind not in uf.DEFAULT_SECTIONS:
        raise Http404
    action = request.POST.get('action')

    if action == 'reset':
        UserFormat.objects.filter(user=request.user, kind=kind).delete()
        messages.success(request, 'Sections are back to the default format.')

    elif action == 'upload':
        allowed, _status, gate_msg = subscription_gate(request.user)
        sample = request.FILES.get('sample')
        if not allowed:
            messages.error(request, gate_msg)
        elif not sample:
            messages.error(request, 'Choose a sample file first.')
        else:
            try:
                sections = uf.analyse_sample(kind, uf.extract_text(sample))
                uf.save_sections(request.user, kind, sections, sample_name=sample.name)
                messages.success(request, 'Sample analysed. Check the sections below and save any changes.')
            except ValueError as exc:
                messages.error(request, str(exc))
            except Exception:
                logger.exception('Format sample analysis failed')
                messages.error(request, 'The sample could not be analysed. Try again shortly.')

    elif action == 'save':
        sections = uf.clean_sections(kind, _posted_sections(request.POST))
        if not any(s['on'] for s in sections):
            messages.error(request, 'Keep at least one section switched on.')
        else:
            uf.save_sections(request.user, kind, sections)
            messages.success(request, 'Your sections are saved.')

    if action == 'upload' and request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        notes = list(messages.get_messages(request))
        ok = bool(notes) and notes[-1].level_tag == 'success'
        text = ('AI will draft to match your sample. Click Generate to see the output.'
                if ok else str(notes[-1]) if notes else 'Something went wrong.')
        return JsonResponse({'ok': ok, 'message': text})
    return _back(request, kind)


def handle_logo(request):
    """Upload or remove the student's logo and report the outcome."""
    from .user_logo import remove_logo, save_logo
    if 'remove_logo' in request.POST:
        remove_logo(request.user)
        messages.success(request, 'Logo removed.')
        return
    upload = request.FILES.get('custom_logo')
    if not upload:
        messages.error(request, 'Choose an image first.')
        return
    try:
        save_logo(request.user, upload)
        messages.success(request, 'Logo saved. Rebuild to see it on your files.')
    except ValueError as exc:
        messages.error(request, str(exc))


@login_required
@require_POST
def logo_upload(request):
    handle_logo(request)
    return _back(request, 'pptx')
