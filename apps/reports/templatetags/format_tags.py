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
