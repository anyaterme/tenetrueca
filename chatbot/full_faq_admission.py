"""Present the model's application of a revision-checked FAQ to one admission intent."""
import re
from decimal import Decimal
from typing import NamedTuple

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
    'exclusions': (*EXCLUDED, 'usually_oversize', 'over_limit', 'size_unclear', 'small_appliance'),
}
ACTIONS = ('drop_off', 'list', 'register')
MISSING_FACTS = ('none', 'item_type', 'dimensions')
# The model binds a literal measurement to an item. Arithmetic is local so a
# wrong basis cannot make an explicitly oversized item eligible for exchange.
NUMBER = r'\d{1,5}(?:[.,]\d{1,4})?'
UNIT_NAMES = {
    'cm': ('cm', 'centímetro', 'centímetros', 'centimeter', 'centimeters', 'centimetre', 'centimetres'),
    'mm': ('mm', 'milímetro', 'milímetros', 'millimeter', 'millimeters', 'millimetre', 'millimetres'),
    'm': ('m', 'metro', 'metros', 'meter', 'meters', 'metre', 'metres'),
    'in': ('in', 'inch', 'inches', 'pulgada', 'pulgadas'),
}
UNITS = {name: key for key, names in UNIT_NAMES.items() for name in names}
UNIT = '|'.join(sorted(UNITS, key=len, reverse=True))
AXIS = rf'({NUMBER})(?:\s*({UNIT}))?'
TRIPLE = r'\s*(?:[x×]|\bby\b|\bpor\b)\s*'.join([AXIS] * 3)
THREE_AXES = re.compile(TRIPLE, re.I)
TRIPLE_IN_TEXT = re.compile(rf'(?<![\w.,])(?:{TRIPLE})(?!\w|[.,]\d)', re.I)
ONE_AXIS = re.compile(rf'({NUMBER})\s*({UNIT})(?:\s+(?:de\s+)?(?:alto|ancho|fondo|altura|'
                      r'anchura|profundidad|high|tall|wide|deep|long))?', re.I)
CM_PER_UNIT = {'mm': Decimal('0.1'), 'cm': 1, 'm': 100, 'in': Decimal('2.54')}


class SizeCheck(NamedTuple):
    exceeds: bool
    assumes_cm: bool


def _size_limit(quote, separate_unit):
    """Check only decisive measurements; one short side cannot establish a fit."""
    match = THREE_AXES.fullmatch(quote)
    if match:
        pairs = list(zip(match.groups()[::2], match.groups()[1::2]))
    elif single := ONE_AXIS.fullmatch(quote):
        pairs = [single.groups()]
    else:
        return None
    unitless = not separate_unit and all(not unit for _, unit in pairs)
    trailing_unit = pairs[-1][1] or separate_unit
    if not unitless and not trailing_unit and any(not unit for _, unit in pairs):
        return None
    lengths = [Decimal(value.replace(',', '.')) * CM_PER_UNIT[UNITS[(unit or trailing_unit or 'cm').lower()]]
               for value, unit in pairs]
    if max(lengths) > 50 or len(pairs) == 3:
        return SizeCheck(max(lengths) > 50, unitless)
    return None


def _quoted(value, spans):
    return any(re.search(rf'(?<!\w){re.escape(value)}(?!\w)', span, re.I) for span in spans)


def _measurement_supported(quote, spans):
    if THREE_AXES.fullmatch(quote):
        # Reject substrings that would discard a unit or part of a decimal.
        return any(match[0].casefold() == quote.casefold() for text in spans
                   for match in TRIPLE_IN_TEXT.finditer(text))
    return any(re.search(rf'(?<![\w.,]){re.escape(quote)}(?!\w|[.,]\d)', span, re.I) for span in spans)


def _size_statement(size, measurements, english):
    if size and size.assumes_cm:
        return ('If those measurements are in centimetres, it meets the size limit.' if english else
                'Si las medidas son en centímetros, cumple el límite de tamaño.')
    if size:
        return 'It meets the size limit.' if english else 'Cumple el límite de tamaño.'
    if ONE_AXIS.fullmatch(measurements):
        return ('That side is within the 50 cm limit. The limit applies to each side.' if english else
                'Ese lado cumple el límite de 50 cm. El máximo se aplica a cada lado.')
    return ('It depends. The size limit is 50 × 50 × 50 cm.' if english else
            'Depende. El límite de tamaño es de 50 × 50 × 50 cm.')


def render_admission(part, request, fragments, language, prior_users=()):
    if set(part) != {'kind', 'source_id', 'basis', 'action', 'item', 'missing', 'measurements', 'unit'}:
        raise ProviderError('invalid_grounding')
    basis, action, item = part['basis'], part['action'], part['item']
    missing, measurements = part['missing'], part['measurements']
    unit = part['unit']
    spans = (request, *prior_users)
    if (not isinstance(basis, str) or action not in ACTIONS or missing not in MISSING_FACTS
            or not isinstance(item, str) or len(item) > 80
            or item and (not re.fullmatch(r"[^\W_]+(?:[ ’'-][^\W_]+){0,9}", item) or not _quoted(item, spans))
            or not isinstance(unit, str) or unit and unit.lower() not in UNITS
            or not isinstance(measurements, str) or len(measurements) > 120):
        raise ProviderError('invalid_grounding')
    if item and _quoted(item, (request,)):
        # "Mi batidora" can be referred to later as "la batidora".
        subject = re.sub(r'^(?:el|la|los|las|un|una|unos|unas|mi|mis|a|an|the|my|our) ', '', item, flags=re.I)
        prior_users = [turn for turn in prior_users if _quoted(subject, (turn,))]
    if unit and (not measurements or not _quoted(unit, (request, *prior_users))):
        raise ProviderError('invalid_grounding')
    if measurements and not _measurement_supported(measurements, (request,)):
        if TRIPLE_IN_TEXT.search(request) or not _measurement_supported(measurements, prior_users):
            raise ProviderError('invalid_grounding')
        # The user can correct the unit of an earlier measurement without repeating its numbers.
        axes = THREE_AXES.fullmatch(measurements) or ONE_AXIS.fullmatch(measurements)
        if axes and unit and _quoted(unit, (request,)):
            measurements = ' × '.join(axes.groups()[::2]) + ' ' + unit
    faq = 'admission' if basis in INCLUDED else 'exclusions'
    if basis not in REASONS[faq] or action == 'register' and basis not in ('small_appliance', 'ewaste'):
        raise ProviderError('invalid_grounding')
    reviewed = reviewed_answer(faq, fragments, language)
    if not reviewed or reviewed[1].source.source_id != part['source_id']:
        raise ProviderError('invalid_grounding')

    size = _size_limit(measurements, unit)
    # A measured violation takes precedence over an otherwise eligible category.
    # Cite the verified limit itself if the selected eligibility FAQ lacks it.
    appliance_listing = basis == 'small_appliance' and action == 'list'
    if (size and size.exceeds and action != 'register' and not appliance_listing
            and (basis not in EXCLUDED or basis == 'ewaste' and action == 'drop_off')):
        reviewed = reviewed_answer('exclusions', fragments, language)
        if not reviewed:
            raise ProviderError('invalid_grounding')
        basis = 'over_limit'
    elif size and basis in ('usually_oversize', 'over_limit'):
        # Actual dimensions supersede assumptions about a conventional model.
        basis = 'size_unclear'

    sources = [reviewed[1]]
    known_item = bool(item)
    english = language == 'en'
    if english:
        # A literal evidence span is not necessarily a complete English noun phrase.
        item = 'this item'
    elif item:
        first, space, rest = item.partition(' ')
        item = {'mi': 'tu', 'mis': 'tus'}.get(first.casefold(), first) + space + rest
    else:
        item = 'ese artículo'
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
    elif basis == 'ewaste' or action == 'register':
        text = ('Electrical waste cannot be listed for exchange.' if english else
                'Los residuos eléctricos quedan fuera del catálogo de intercambio.')
        if action == 'register':
            text += (' The admission FAQ does not describe a separate registration process for electrical waste.'
                     if english else ' La FAQ de admisión no describe un trámite específico de registro para RAEE.')
        text += (' The published exception allows staff to accept small appliances up to 50 × 50 × 50 cm at drop-off.'
                 if english else ' La excepción publicada permite al personal aceptar pequeños electrodomésticos '
                 'de hasta 50 × 50 × 50 cm en la entrega física.')
        points_key = 'publication_points' if action == 'register' else 'delivery_points'
        points = reviewed_answer(points_key, fragments, language)
        if points:
            sources.append(points[1])
            text += '\n\n' + points[0]
        else:
            text += (' An accepted small appliance can earn points.' if english else
                     ' La entrega aceptada de un pequeño electrodoméstico puede dar puntos.')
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
        if size:
            if size.assumes_cm:
                text = (f'If those measurements are in centimetres, you cannot {operation} because one side exceeds 50 cm.'
                        if english else f'Si las medidas son en centímetros, no puedes {operation} porque un lado supera los 50 cm.')
            else:
                text = (f'No, you cannot {operation} because one side exceeds 50 cm.'
                        if english else f'No, no puedes {operation} porque un lado supera los 50 cm.')
    elif basis == 'size_unclear':
        text = _size_statement(size, measurements, english)
        if size:
            text += (' Eligibility also depends on the type of item.' if english else
                     ' La admisión también depende del tipo de artículo.')
    else:
        if action == 'list':
            text = f'No, you cannot {operation}.' if english else f'No, no puedes {operation}.'
            if size and size.exceeds:
                if size.assumes_cm:
                    text += (' If the measurements are in centimetres, it also exceeds the drop-off size limit.'
                             if english else ' Si las medidas son en centímetros, también supera el límite para la entrega.')
                else:
                    text += (' It also exceeds the 50 cm drop-off limit on at least one side.' if english else
                             ' Además, al menos un lado supera el límite de 50 cm para la entrega.')
                return text, sources
        elif missing == 'item_type' and not known_item:
            text = (_size_statement(size, measurements, english) if measurements else
                    ('It depends on the appliance.' if english else 'Depende del electrodoméstico.'))
        elif size:
            # A size without a unit supports a conditional conclusion only.
            dims = re.sub(r'\s*[x×]\s*', ' × ', measurements, flags=re.I)
            if size.assumes_cm:
                text = (f'Yes, if {dims} is in centimetres, you can bring {item} for staff to assess as a small appliance.'
                        if english else f'Sí, si {dims} son centímetros, puedes llevar {item} '
                        'para que el personal valore su entrega como pequeño electrodoméstico.')
            else:
                if unit and not any(THREE_AXES.fullmatch(measurements).groups()[1::2]):
                    dims += ' ' + UNITS[unit.lower()]
                text = (f'Yes, those dimensions ({dims}) are within the limit. You can {operation} if staff accept it as a small appliance.'
                        if english else f'Sí, con esas medidas ({dims}) cabe dentro del límite. '
                        f'Puedes {operation} si el personal lo acepta como pequeño electrodoméstico.')
        else:
            text = (f'Yes, you can {operation} if it qualifies as a small appliance and fits within 50 × 50 × 50 cm.'
                    if english else f'Sí, puedes {operation} si es un pequeño electrodoméstico y cabe en 50 × 50 × 50 cm.')
        if action == 'list' or missing == 'item_type' and not known_item:
            text += (' Small appliances within 50 × 50 × 50 cm can be dropped off outside the exchange catalogue.'
                     if english else ' Los pequeños electrodomésticos de hasta 50 × 50 × 50 cm se pueden entregar fuera del catálogo de intercambio.')
        else:
            text += ' It stays outside the exchange catalogue.' if english else ' Queda fuera del catálogo de intercambio.'
        points = reviewed_answer('delivery_points', fragments, language)
        if points:
            sources.append(points[1])
            text += (' You earn 100 points when staff accept the item at drop-off.' if english else
                     ' Recibirás 100 puntos cuando el personal acepte la entrega física.')
        else:
            text += (' An accepted delivery can earn points.' if english else ' La entrega aceptada puede dar puntos.')

    if basis == 'size_unclear' or basis in ('small_appliance', 'ewaste') and action == 'drop_off':
        if missing == 'item_type' and not known_item:
            text += ' What type of item is it?' if english else ' ¿De qué tipo de artículo se trata?'
        elif missing == 'dimensions' and size is None:
            if measurements:
                text += ' How long are the remaining sides?' if english else ' ¿Cuánto miden los lados que faltan?'
            else:
                text += ' What are its dimensions?' if english else ' ¿Cuánto mide de alto, ancho y fondo?'
    return text, sources
