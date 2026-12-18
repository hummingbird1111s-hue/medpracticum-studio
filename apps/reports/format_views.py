import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.payments.gating import subscription_gate

from . import user_format as uf

logger = logging.getLogger(__name__)


def _back(request, kind):
    name = 'report_options' if kind == 'report' else 'pptx_options'
    attachment = request.POST.get('attachment_id', '')
    query = f'?attachment_id={attachment}' if attachment.isdigit() else ''
    return redirect(reverse(name) + query)


def _ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


@login_required
@require_POST
def format_settings(request, kind):
    if kind not in uf.DEFAULT_SECTIONS:
        raise Http404
    action = request.POST.get('action')
    user = request.user
    ok, note = True, ''

    try:
        if action == 'reset':
            uf.reset_format(user, kind)
            note = 'Back to the default format.'

        elif action == 'upload':
            allowed, _status, gate_msg = subscription_gate(user)
            sample = request.FILES.get('sample')
            if not allowed:
                raise ValueError(gate_msg)
            if not sample:
                raise ValueError('Choose a sample file first.')
            sections, style = uf.analyse_sample(kind, uf.extract_text(sample))
            uf.save_sections(user, kind, sections, sample_name=sample.name)
            uf.save_brief(user, kind, style)
            note = ('Analysis complete. The AI will draft to match your sample. '
                    'Click Generate report to see the output. The default format is fine too.'
                    if kind == 'report' else
                    'Analysis complete. The AI will draft the slides to match your sample. '
                    'Click Build presentation to see the output. The default format is fine too.')

        elif action == 'add':
            uf.add_section(user, kind, request.POST.get('title', ''), request.POST.get('note', ''))
            note = 'Section added. You will find it in the list of sections below.'

        elif action == 'toggle':
            uf.toggle_section(user, kind, request.POST.get('key', ''), bool(request.POST.get('on')))
            note = 'Saved.'

        elif action == 'remove':
            uf.remove_section(user, kind, request.POST.get('key', ''))
            note = 'Section removed.'
        else:
            raise Http404
    except ValueError as exc:
        ok, note = False, str(exc)
    except Http404:
        raise
    except Exception:
        logger.exception('Format action %s failed', action)
        ok, note = False, ('The sample could not be analysed. Try again shortly.'
                           if action == 'upload' else 'That did not work. Try again.')

    if _ajax(request):
        return JsonResponse({'ok': ok, 'message': note})
    (messages.success if ok else messages.error)(request, note)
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
