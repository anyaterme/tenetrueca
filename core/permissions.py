from dataclasses import dataclass

from django.db.models import BigIntegerField, Case, OuterRef, Q, Subquery, When
from django.db.models.functions import Coalesce

from accounts.models import UserCenterAccess
from catalog.models import Destination
from inventory.models import ReceptionInspection
from backoffice.permissions import user_can_manage_staff as has_staff_management_permission
from core.roles import (
    ROLE_FUNCTIONAL_ADMIN,
    ROLE_MODERATOR,
    ROLE_STAFF_ADMIN,
    ROLE_STAFF_MANAGER,
    ROLE_TECH_ADMIN,
)
from locations.models import RecyclingCenter


def user_is_administrator(user):
    if not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or user.groups.filter(name=ROLE_STAFF_ADMIN).exists()


def user_is_manager(user):
    if not user.is_authenticated or not user.is_active or user_is_administrator(user):
        return False
    return user.groups.filter(name=ROLE_STAFF_MANAGER).exists()


def manager_operational_center(user):
    """Return the manager's only active center, or None for an invalid/empty scope."""
    if not user_is_manager(user):
        return None
    centers = list(
        RecyclingCenter.objects.filter(
            is_active=True,
            staff_accesses__user=user,
            staff_accesses__is_active=True,
        )
        .distinct()
        .order_by('pk')[:2]
    )
    return centers[0] if len(centers) == 1 else None


@dataclass(frozen=True)
class OperationalScope:
    is_administrator: bool
    is_manager: bool
    center: RecyclingCenter | None

    @property
    def has_operational_scope(self):
        return self.is_administrator or (self.is_manager and self.center is not None)


def operational_scope(user):
    is_administrator = user_is_administrator(user)
    is_manager = user_is_manager(user)
    return OperationalScope(
        is_administrator=is_administrator,
        is_manager=is_manager,
        center=manager_operational_center(user) if is_manager else None,
    )


def scope_queryset(user, queryset, *, center_lookup):
    """Apply the Administrador/Gestor operational boundary to a queryset."""
    scope = operational_scope(user)
    if scope.is_administrator:
        return queryset
    if scope.is_manager:
        if scope.center is None:
            return queryset.none()
        return queryset.filter(**{center_lookup: scope.center})
    return queryset


def current_transfer():
    return Q(category__destination=Destination.RECYCLING) | Q(
        inventory_object__receipt_destination=Destination.RECYCLING
    )


def publication_operational_center():
    accepted = ReceptionInspection.objects.filter(
        publication_id=OuterRef('pk'), decision=ReceptionInspection.Decision.ACCEPT
    )
    return Coalesce(
        Case(When(~current_transfer(), then='inventory_object__center_id')),
        'routed_center_id',
        Case(When(current_transfer(), then=Subquery(accepted.order_by().values('center_id')[:1]))),
        'inventory_object__center_id', 'submitter__habitual_recycling_center_id',
        output_field=BigIntegerField(),
    )


def scope_publications(user, queryset):
    """Scope publications using their operational center before/after reception."""
    scope = operational_scope(user)
    if scope.is_administrator:
        return queryset
    queryset = queryset.alias(operational_center_id=publication_operational_center())
    if scope.is_manager:
        if scope.center is None:
            return queryset.none()
        return queryset.filter(operational_center_id=scope.center.pk)
    # An earlier RAEE submission must never restrict an ordinary exchange workflow.
    return queryset.filter(
        (~current_transfer() & Q(routed_center__isnull=True)) | Q(operational_center_id__in=allowed_reception_centers(user))
    )


def scope_reservations(user, queryset):
    return scope_queryset(
        user,
        queryset,
        center_lookup='inventory_item__center',
    )


def user_can_moderate(user):
    if not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or user.groups.filter(
        name__in=(ROLE_STAFF_ADMIN, ROLE_STAFF_MANAGER, ROLE_MODERATOR)
    ).exists()


def allowed_reception_centers(user):
    centers = RecyclingCenter.objects.filter(is_active=True)
    if not user.is_authenticated or not user.is_active:
        return centers.none()
    if user_is_administrator(user):
        return centers
    if user_is_manager(user):
        center = manager_operational_center(user)
        return centers.filter(pk=center.pk) if center is not None else centers.none()
    return centers.filter(
        staff_accesses__user=user,
        staff_accesses__is_active=True,
        staff_accesses__role__in=(
            UserCenterAccess.ScopeRole.OPERATOR,
            UserCenterAccess.ScopeRole.SUPERVISOR,
        ),
    ).distinct()


def user_can_receive(user):
    return allowed_reception_centers(user).exists()


def user_can_access_backoffice(user):
    return bool(
        user.is_authenticated
        and user.is_active
        and (
            user.is_staff
            or user_is_manager(user)
            or user_can_moderate(user)
            or user_can_receive(user)
        )
    )


def _user_has_admin_role(user):
    if not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or user.groups.filter(
        name__in=(ROLE_STAFF_ADMIN, ROLE_FUNCTIONAL_ADMIN, ROLE_TECH_ADMIN)
    ).exists()


def user_can_manage_users(user):
    if user_is_manager(user):
        return False
    return _user_has_admin_role(user) or user.has_perm('accounts.view_user')


def user_can_manage_staff(user):
    if user_is_manager(user):
        return False
    return has_staff_management_permission(user)
