"""Versioned amounts used by the points ledger and the public portal."""
import logging
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models.functions import Now
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from accounts.models import User
from audit.models import AuditEvent
from configuration.permissions import MANAGE_POINTS, can_use_configuration_feature, direct_configuration_grants
from configuration.models import FunctionalRule
from configuration.point_errors import report_write_failure


@dataclass(frozen=True)
class PointRule:
    key: str
    name: str
    description: str
    event: str
    sign: int
    lock_id: int


REGISTRATION = PointRule('puntos-registro', _('Puntos de bienvenida'),
    _('Bono único por el registro público de un ciudadano.'), _('Primera activación pública'), 1, 1)
DELIVERY = PointRule('puntos-deposito-base', _('Entrega de artículo'),
    _('Abono por un artículo aceptado, incluida la entrega para transferencia RAE.'),
    _('Aceptación de la entrega física'), 1, 2)
PICKUP = PointRule('coste-recogida-base', _('Retirada de artículo'),
    _('Cargo por un artículo recogido en el punto limpio.'), _('Recogida física'), -1, 3)
RULES = {rule.key: rule for rule in (REGISTRATION, DELIVERY, PICKUP)}
logger = logging.getLogger(__name__)


class InvalidPointRule(ValidationError):
    pass


class StalePointRule(ValidationError):
    pass


def lock_rule(rule, *, exclusive=False):
    # The key remains stable when the current version row is replaced. Multiple
    # movements can use it concurrently; a change waits for them to commit.
    if connection.vendor == 'postgresql':
        function = 'pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT {function}(%s, %s)', [817239, rule.lock_id])


def validate_amount(value):
    if type(value) is not int or not 1 <= value <= 32767:
        raise ValidationError(_('Introduce un importe entero entre 1 y 32767.'))


def active_versions(rules, *, public=False):
    keys = {rule.key for rule in rules}
    rows = FunctionalRule.objects.filter(key__in=keys, is_active=True, effective_to__isnull=True,
                                         effective_from__lte=Now())
    if public:
        rows = rows.only('key', 'value_type', 'value')
    versions = {}
    try:
        for row in rows:
            if row.key in versions or row.value_type != FunctionalRule.ValueType.INTEGER:
                raise ValidationError('Invalid or duplicate version')
            validate_amount(row.value)
            versions[row.key] = row
        if versions.keys() != keys:
            raise ValidationError('Missing version')
    except ValidationError:
        logger.error('Invalid current point configuration for %s', sorted(keys), exc_info=True)
        raise InvalidPointRule(_('La regla de puntos no está disponible. Inténtalo más tarde.')) from None
    return versions


def current_version(rule):
    return active_versions([rule])[rule.key]


@report_write_failure
@transaction.atomic
def change_amount(rule, *, expected_version, value, reason, actor):
    validate_amount(value)
    reason = reason.strip() if isinstance(reason, str) else ''
    if not reason:
        raise ValidationError(_('Indica el motivo de la modificación.'))
    # Permission grants and revocations lock the same account in the lifecycle hooks.
    # NO KEY UPDATE also allows a movement by this operator to finish its audit FK
    # checks while we wait for the movement's shared rule lock.
    actor = User.objects.select_for_update(no_key=True).get(pk=actor.pk)
    if not can_use_configuration_feature(direct_configuration_grants(actor), MANAGE_POINTS):
        raise PermissionDenied
    lock_rule(rule, exclusive=True)
    old = current_version(rule)
    if old.version != expected_version:
        raise StalePointRule(_('Otro administrador ha modificado la regla. Revisa el valor vigente.'))
    if old.value == value:
        return old
    now = timezone.now()
    FunctionalRule.objects.filter(pk=old.pk).update(is_active=False, effective_to=now)
    new = FunctionalRule.objects.create(key=rule.key, version=old.version + 1,
        name=old.name, description=old.description, value_type=old.value_type, value=value,
        effective_from=now, created_at=now, changed_by=actor, change_reason=reason, origin='backoffice')
    AuditEvent.objects.create(actor=actor, action='points.rule.changed', entity='FunctionalRule',
        entity_id=str(new.pk), source=new.origin, before={'version': old.version, 'value': old.value},
        after={'version': new.version, 'value': value}, metadata={'key': rule.key, 'reason': reason})
    return new


def public_amounts():
    versions = active_versions(RULES.values(), public=True)
    return {
        'registration': versions[REGISTRATION.key].value,
        'delivery': versions[DELIVERY.key].value,
        'pickup': versions[PICKUP.key].value,
    }
