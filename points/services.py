import logging

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils.translation import gettext as _

from audit.models import AuditEvent
from configuration.point_errors import report_write_failure
from configuration.point_rules import DELIVERY, PICKUP, REGISTRATION, InvalidPointRule, current_version, lock_rule
from points.models import PointMovement


logger = logging.getLogger(__name__)

MOVEMENT_RULES = {
    PointMovement.Reason.REGISTRATION: REGISTRATION,
    PointMovement.Reason.OBJECT_ACCEPTED: DELIVERY,
    PointMovement.Reason.OBJECT_PICKED_UP: PICKUP,
}


class InsufficientPoints(ValidationError):
    pass


def points_balance(user):
    return user.point_movements.aggregate(total=Sum('amount'))['total'] or 0


def _locked_user(user):
    return get_user_model().objects.select_for_update().get(pk=user.pk)


@transaction.atomic
def ensure_sufficient_points(*, user, required=None):
    locked_user = _locked_user(user)
    if required is None:
        lock_rule(PICKUP)
        required = current_version(PICKUP).value
    balance = points_balance(locked_user)
    if balance < required:
        raise InsufficientPoints(
            _('No tienes saldo suficiente. Necesitas %(required)s puntos y dispones de %(balance)s.')
            % {'required': required, 'balance': balance}
        )
    return balance


@report_write_failure
@transaction.atomic
def create_point_movement(*, user, amount=None, reason, reference, operation=None, actor=None):
    rule = MOVEMENT_RULES.get(reason)
    if rule is None:
        raise ValidationError(_('La cantidad no corresponde al motivo del movimiento.'))
    locked_user = _locked_user(user)
    existing = PointMovement.objects.filter(reference=reference).first()
    if existing is None and reason == PointMovement.Reason.REGISTRATION:
        # Legacy imports may use another reference. An existing credit is sufficient.
        legacy = list(locked_user.point_movements.filter(reason=reason)[:2])
        if len(legacy) > 1:
            logger.error('Multiple legacy welcome credits for account %s', locked_user.pk)
            raise InvalidPointRule(_('La regla de puntos no está disponible. Inténtalo más tarde.'))
        existing = legacy[0] if legacy else None
    if existing is not None:
        if existing.user_id != locked_user.pk or (amount is not None and existing.amount != amount) or existing.reason != reason:
            raise ValidationError(_('La referencia de puntos ya está asociada a otro movimiento.'))
        return existing, False

    lock_rule(rule)
    version = current_version(rule)
    applied = rule.sign * version.value
    if amount is not None and amount != applied:
        raise ValidationError(_('La cantidad no corresponde al motivo del movimiento.'))
    amount = applied
    balance_before = points_balance(locked_user)
    balance_after = balance_before + amount
    if balance_after < 0:
        raise InsufficientPoints(
            _('No tienes saldo suficiente. Necesitas %(required)s puntos y dispones de %(balance)s.')
            % {'required': -amount, 'balance': balance_before}
        )

    try:
        with transaction.atomic():
            movement = PointMovement.objects.create(
                user=locked_user,
                amount=amount,
                reason=reason,
                reference=reference,
                operation=operation,
                rule_version=version,
            )
    except IntegrityError:
        movement = PointMovement.objects.filter(reference=reference).first()
        if movement is None:
            raise
        if movement.user_id != locked_user.pk or movement.amount != amount or movement.reason != reason:
            raise ValidationError(_('La referencia de puntos ya está asociada a otro movimiento.'))
        return movement, False

    AuditEvent.objects.create(
        actor=actor or locked_user,
        action='points.movement.created',
        entity='PointMovement',
        entity_id=str(movement.pk),
        source='service',
        before={'balance': balance_before},
        after={'balance': balance_after, 'amount': amount},
        metadata={
            'user_id': locked_user.pk,
            'reason': reason,
            'rule': rule.key,
            'version': version.version,
            'reference': reference,
            'operation_id': operation.pk if operation else None,
        },
    )
    return movement, True


def award_registration_points(*, user):
    return create_point_movement(
        user=user,
        reason=PointMovement.Reason.REGISTRATION,
        reference=f'account-registration:{user.pk}',
        actor=user,
    )


def award_accepted_object_points(*, inventory_item, operation, actor):
    return create_point_movement(
        user=inventory_item.owner,
        reason=PointMovement.Reason.OBJECT_ACCEPTED,
        reference=f'object-accepted:{inventory_item.pk}',
        operation=operation,
        actor=actor,
    )


def charge_pickup_points(*, reservation, operation, actor):
    return create_point_movement(
        user=reservation.user,
        reason=PointMovement.Reason.OBJECT_PICKED_UP,
        reference=f'reservation-pickup:{reservation.pk}',
        operation=operation,
        actor=actor,
    )
