from django import template

from .. import user_format as uf

register = template.Library()


@register.inclusion_tag('reports/_format_panel.html', takes_context=True)
def format_panel(context, kind):
    user = context['request'].user
    return {
        'kind': kind,
        'sections': uf.sections_for(user, kind),
        'saved': uf.saved_format(user, kind),
        'session': context.get('session'),
        'csrf_token': context.get('csrf_token'),
    }


@register.simple_tag(takes_context=True)
def user_logo(context):
    from ..user_logo import logo_uri
    return logo_uri(context['request'].user)


@register.inclusion_tag('reports/_logo_panel.html', takes_context=True)
def logo_panel(context):
    from ..user_logo import logo_uri
    return {'uri': logo_uri(context['request'].user), 'session': context.get('session'),
            'csrf_token': context.get('csrf_token')}
