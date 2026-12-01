from django import template
from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext

from catalog.models import Category, Destination

register = template.Library()


@register.inclusion_tag('publications/_transfer_notice.html', takes_context=True)
def transfer_notice(context, form=None):
    """Use the same provisional text for the final form and its confirmation."""
    request = context.get('request')
    language = translation.get_language()
    if request:
        language = getattr(request, 'LANGUAGE_CODE', None) or (
            translation.get_language_from_request(request)
            if request.headers.get('Accept-Language') or settings.LANGUAGE_COOKIE_NAME in request.COOKIES else language
        )
    language = 'en' if (language or '').lower().startswith('en') else 'es'
    with translation.override(language):
        text = gettext('Este producto es un RAEE y no se añadirá al catálogo de intercambio de TRUEC@. '
                       'Sin embargo, recibirás los puntos correspondientes cuando el personal del Punto Limpio confirme su entrega.')
    if form is None:
        return {'text': text, 'language': language}
    ids = {str(pk) for pk in Category.objects.filter(destination=Destination.RECYCLING).values_list('pk', flat=True)}
    selected = form['category'].value()
    if 'parent_category' in form.fields:
        selected = selected or form['parent_category'].value()
    else:
        accepted = form['accepted_suggestions'].value() or []
        for suggestion in form.suggestions:
            if suggestion['field'] == 'category' and suggestion['id'] in accepted:
                selected = form['suggestion_' + suggestion['id']].value()
    return {'text': text, 'language': language, 'interactive': True, 'ids': ' '.join(sorted(ids)), 'hidden': str(selected) not in ids}
