from django import template

from .. import user_format as uf

register = template.Library()


@register.inclusion_tag('reports/_format_panel.html', takes_context=True)
def format_panel(context, kind):
    user = context['request'].user
    saved = uf.saved_format(user, kind)
    return {
        'kind': kind,
        'saved': saved,
        'matched': [s for s in saved.sections if s['on']] if saved and saved.sample_name else [],
        'session': context.get('session'),
        'csrf_token': context.get('csrf_token'),
    }


@register.inclusion_tag('reports/_custom_rows.html', takes_context=True)
def custom_rows(context, kind):
    user = context['request'].user
    saved = uf.saved_format(user, kind)
    rows = [s for s in saved.sections if s.get('custom')] if saved and saved.sections else []
    return {'kind': kind, 'rows': rows, 'session': context.get('session')}


@register.simple_tag(takes_context=True)
def user_logo(context):
    from ..user_logo import logo_uri
    return logo_uri(context['request'].user)


@register.inclusion_tag('reports/_logo_panel.html', takes_context=True)
def logo_panel(context):
    from ..user_logo import logo_uri
    return {'uri': logo_uri(context['request'].user), 'session': context.get('session'),
            'csrf_token': context.get('csrf_token')}
