import logging

from django import template

from .. import user_format as uf

register = template.Library()
logger = logging.getLogger(__name__)


@register.inclusion_tag('reports/_format_panel.html', takes_context=True)
def format_panel(context, kind):
    user = context['request'].user
    saved = uf.saved_format(user, kind)
    return {
        'kind': kind,
        'saved': saved,
        'matched': [],
        'session': context.get('session'),
        'csrf_token': context.get('csrf_token'),
    }


def _sections(context, kind):
    try:
        return uf.sections_for(context['request'].user, kind)
    except Exception:
        logger.exception('Could not read sections')
        return uf.default_sections(kind)


@register.inclusion_tag('reports/_custom_rows.html', takes_context=True)
def custom_rows(context, kind):
    return {'kind': kind, 'rows': [s for s in _sections(context, kind) if s.get('custom')],
            'session': context.get('session')}


@register.inclusion_tag('reports/_sections_card.html', takes_context=True)
def sections_card(context, kind):
    return {'kind': kind, 'rows': _sections(context, kind), 'session': context.get('session')}


@register.inclusion_tag('reports/_add_box.html')
def add_box(kind):
    return {'kind': kind, 'word': 'section' if kind == 'report' else 'slide'}


@register.simple_tag(takes_context=True)
def user_logo(context):
    from ..user_logo import logo_uri
    return logo_uri(context['request'].user)


@register.inclusion_tag('reports/_logo_panel.html', takes_context=True)
def logo_panel(context):
    from ..user_logo import logo_uri
    return {'uri': logo_uri(context['request'].user), 'session': context.get('session'),
            'csrf_token': context.get('csrf_token')}
