"""Present the model's application of a revision-checked FAQ to one admission intent."""
import re

from .knowledge.reviewed_faq import reviewed_answer
from .safety import ProviderError


# These are reasons documented in the two reviewed FAQs, not an item classifier.
# The model selects the applicable reason using the whole request and its conditions.
INCLUDED = {
    'sports': ('artículos deportivos', 'sports equipment'),
    'toys': ('juguetes', 'toys'),
    'childrens_accessories': ('accesorios infantiles', 'children’s accessories'),
    'household': ('artículos para el hogar', 'household items'),
}
EXCLUDED = {
    'clothing': ('ropa', 'clothing'),
    'footwear': ('calzado', 'footwear'),
    'ewaste': ('residuos eléctricos y electrónicos', 'electrical and electronic waste'),
    'large_appliances': ('grandes electrodomésticos', 'large appliances'),
    'food': ('alimentos', 'food'),
    'drinks': ('bebidas', 'drinks'),
    'plants': ('plantas', 'plants'),
}
REASONS = {
    'admission': tuple(INCLUDED),
    'exclusions': (*EXCLUDED, 'usually_oversize', 'over_limit', 'size_unclear', 'small_appliance', 'appliance_unspecified'),
}
ACTIONS = ('drop_off', 'list')


def _item_in_request(item, request):
    # Only the user's noun phrase can enter the reviewed wording. For a pronoun,
    # an earlier mention or a mixed-language turn, the model can leave item empty.
    if not isinstance(item, str) or len(item) > 80:
        return False
    if not item:
        return True
    return (re.fullmatch(r"[^\W_]+(?:[ ’'-][^\W_]+){0,9}", item) is not None
            and re.search(rf'(?<!\w){re.escape(item)}(?!\w)', request, re.IGNORECASE) is not None)


def render_admission(part, request, fragments, language):
    if set(part) != {'kind', 'source_id', 'basis', 'action', 'item'}:
        raise ProviderError('invalid_grounding')
    basis, action, item = part['basis'], part['action'], part['item']
    if not isinstance(basis, str) or action not in ACTIONS or not _item_in_request(item, request):
        raise ProviderError('invalid_grounding')
    faq = 'admission' if basis in INCLUDED else 'exclusions'
    if basis not in REASONS[faq]:
        raise ProviderError('invalid_grounding')
    reviewed = reviewed_answer(faq, fragments, language)
    if not reviewed or reviewed[1].source.source_id != part['source_id']:
        raise ProviderError('invalid_grounding')

    english = language == 'en'
    if item:
        first, space, rest = item.partition(' ')
        possessives = {'my': 'your', 'our': 'your'} if english else {'mi': 'tu', 'mis': 'tus'}
        item = possessives.get(first.casefold(), first) + space + rest
    else:
        item = 'that item' if english else 'ese artículo'
    if action == 'list':
        operation = f'list {item} in the TRUEC@ catalogue' if english else f'publicar {item} en el catálogo de TRUEC@'
    else:
        operation = f'drop off {item} at TRUEC@' if english else f'depositar {item} en TRUEC@'
    if basis in INCLUDED:
        es, en = INCLUDED[basis]
        text = (f'Yes, you can {operation} if it meets the admission requirements. The exchange accepts {en}. '
                'Staff at the centre check each item.' if english else
                f'Sí, puedes {operation} si cumple las condiciones de admisión. El programa admite {es}. '
                'El personal del centro comprueba cada artículo.')
    elif basis in EXCLUDED:
        es, en = EXCLUDED[basis]
        text = (f'No, you cannot {operation}. The exchange excludes {en}.' if english else
                f'No, no puedes {operation}. El programa excluye la categoría de {es}.')
    elif basis == 'usually_oversize':
        text = (f'No, you cannot normally {operation}. A standard model typically exceeds '
                'the exchange’s size limit of 50 × 50 × 50 cm.' if english else
                f'No, en su tamaño habitual no puedes {operation}. Un modelo convencional suele superar '
                'el máximo de 50 × 50 × 50 cm que admite el programa.')
    elif basis == 'over_limit':
        text = (f'No, you cannot {operation} if any side exceeds 50 cm. The limit applies to height, width and depth.'
                if english else f'No, no puedes {operation} si alguna medida supera los 50 cm. '
                'El límite se aplica al alto, al ancho y al fondo.')
    elif basis == 'size_unclear':
        text = ('It depends on the type of item and its size. The limit is 50 × 50 × 50 cm. '
                'What kind of item is it, and what are its dimensions?' if english else
                'Depende del tipo de artículo y de sus medidas. El máximo es de 50 × 50 × 50 cm. '
                '¿Qué tipo de artículo es y cuánto mide de alto, ancho y fondo?')
    else:
        if action == 'list':
            lead = f'No, you cannot {operation}.' if english else f'No, no puedes {operation}.'
        elif basis == 'appliance_unspecified':
            lead = 'It depends on the appliance.' if english else 'Depende del electrodoméstico.'
        else:
            lead = (f'Yes, you can {operation} if it qualifies as a small appliance and fits within 50 × 50 × 50 cm.'
                    if english else f'Sí, puedes {operation} si es un pequeño electrodoméstico y cabe en 50 × 50 × 50 cm.')
        if action == 'list' or basis == 'appliance_unspecified':
            details = ('Small appliances that fit within 50 × 50 × 50 cm can earn points at drop-off. '
                       'Authorised staff handle them outside the catalogue.' if english else
                       'Si es un pequeño electrodoméstico y cabe en 50 × 50 × 50 cm, su entrega puede dar puntos. '
                       'El personal autorizado lo gestiona fuera del catálogo.')
        else:
            details = ('You can earn points for dropping it off. Authorised staff handle it outside the catalogue.'
                       if english else 'La entrega puede dar puntos. El personal autorizado lo gestiona fuera del catálogo.')
        text = f'{lead} {details}'
        if basis == 'appliance_unspecified' and action == 'drop_off':
            text += ' What type of appliance do you have?' if english else ' ¿Qué tipo de electrodoméstico quieres entregar?'
    return text, reviewed[1]
