from functools import wraps
import logging

from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)


def report_write_failure(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except DatabaseError as error:
            logger.exception('Point transaction failed in %s', function.__name__)
            raise ValidationError(_('No se pudo guardar la operación de puntos. Inténtalo de nuevo.')) from error
    return guarded
