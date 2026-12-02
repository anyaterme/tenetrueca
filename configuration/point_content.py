"""Publication checks for editorial FAQ amounts. Original documents stay untouched."""
import re
import unicodedata

from django.utils.translation import gettext as _

from configuration.point_rules import DELIVERY, PICKUP, REGISTRATION
from faq.models import FAQ


# This is the reviewed wording of the published FAQ. The projection is used
# only for chatbot evidence; editors retain the actual text and revision.
POINTS_TITLE = '¿Cómo consigo puntos?'
POINTS_TEMPLATE = ('1. Al realizar el registro en la web recibirás {registration} puntos. '
                   '2. Al entregar un objeto recibirás {delivery} puntos. '
                   '3. Al retirar un objeto restarás {pickup} puntos.')
POINTS_LAYOUT = re.compile(re.escape(POINTS_TEMPLATE).replace(r'\{registration\}', r'(?P<registration>\d+)')
                           .replace(r'\{delivery\}', r'(?P<delivery>\d+)')
                           .replace(r'\{pickup\}', r'(?P<pickup>\d+)'))
POINT_UNIT = r'\b(?:puntos?(?!\s+limpios?)|points?)\b'
POINTS = re.compile(POINT_UNIT, re.I)
NUMBER = re.compile(r'(?<![\w.,])([−+\-]?\d+(?:[.,]\d+)*)\s*' + POINT_UNIT, re.I)
NUMBER_WORD = re.compile(r'\b(?:un[oa]?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|'
                         r'catorce|quince|dieci\w+|veint\w+|treinta|cuarenta|cincuenta|sesenta|setenta|'
                         r'ochenta|noventa|cien\w*|\w+cient[oa]s|mil|one|two|three|four|five|six|seven|'
                         r'eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|'
                         r'eighty|ninety|hundred|thousand)\b', re.I)
EVENTS = {
    'registration': re.compile(r'registr|activaci|activar|sign.?up|welcom|bienvenida|register|activation'),
    'delivery': re.compile(r'entreg|deposit|drop.off|deliver|staff accept'),
    'pickup': re.compile(r'retir|recog|descuen|deduct|pick.?up|collect|reserv'),
}


def point_faq(title, answer):
    if title == POINTS_TITLE:
        return POINTS_LAYOUT.fullmatch(' '.join(answer.split()))
    return None


def mentions_amount(title, answer):
    text = title + ' ' + answer
    return bool(NUMBER.search(text) or POINTS.search(title) and re.search(r'\d', answer)
                or re.search(POINT_UNIT + r'\s*[:=]\s*\d', text, re.I)
                or any(POINTS.match(text, match.end() + 1) for match in NUMBER_WORD.finditer(text)))


def editorial_text(title, answer, amounts):
    if not mentions_amount(title, answer):
        return answer
    if point_faq(title, answer):
        return POINTS_TEMPLATE.format(**amounts)
    text = unicodedata.normalize('NFKD', (title + ' ' + answer).casefold())
    events = [key for key, pattern in EVENTS.items() if pattern.search(text)]
    values = NUMBER.findall(title + ' ' + answer)
    if len(events) == 1 and values:
        event = events[0]
        if all(v == str(amounts[event]) or (event == 'pickup' and v in ('-' + str(amounts[event]), '−' + str(amounts[event])))
               or (event != 'pickup' and v == '+' + str(amounts[event])) for v in values):
            # Unattributed additional numbers (including amounts written in words) need review.
            remaining = NUMBER.sub('', title + ' ' + answer)
            remaining = re.sub(r'\b\d+\s+(?:días?|days?|horas?|hours?|cm)\b', '', remaining, flags=re.I)
            if not re.search(r'\d', remaining) and not mentions_amount('', remaining):
                return answer
    return None


def editorial_warnings(rows):
    amounts = {name: next(row['current'].value for row in rows if row['rule'] == rule)
               for name, rule in [('registration', REGISTRATION), ('delivery', DELIVERY), ('pickup', PICKUP)]}
    return [_('Revisar los importes de la FAQ «%(title)s».') % {'title': title}
            for title, answer in FAQ.objects.filter(is_published=True).values_list('question', 'answer')
            if editorial_text(title, answer, amounts) != answer]
