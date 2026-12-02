"""Direct backoffice grants. Django's global permission backend stays unchanged."""
from django.contrib.auth.models import Permission

from accounts.models import User
from core.permissions import user_can_access_backoffice
from core.roles import ROLE_STAFF_ADMIN


ACCESS_CONFIGURATION = 'access_configuration'
MANAGE_EMAIL = 'manage_email_configuration'
VIEW_POINTS = 'view_point_rules'
MANAGE_POINTS = 'manage_point_rules'
FEATURE_PERMISSIONS = frozenset({MANAGE_EMAIL, VIEW_POINTS, MANAGE_POINTS})
CONFIGURATION_PERMISSIONS = FEATURE_PERMISSIONS | {ACCESS_CONFIGURATION}


def configuration_permissions(using='default'):
    return Permission.objects.using(using).filter(
        content_type__app_label='configuration',
        codename__in=CONFIGURATION_PERMISSIONS,
    )


def eligible_profile(*, active, staff, status, groups):
    return (
        active and staff and status == User.AccountStatus.ACTIVE
        and groups.filter(name=ROLE_STAFF_ADMIN).exists()
    )


def eligible_for_configuration(user):
    return (
        user.is_authenticated and user.is_staff and user_can_access_backoffice(user)
        and eligible_profile(active=user.is_active, staff=user.is_staff,
                             status=user.account_status, groups=user.groups)
    )


def direct_configuration_grants(user):
    if not eligible_for_configuration(user):
        return frozenset()
    permissions = configuration_permissions(user._state.db).filter(user=user)
    return frozenset(permissions.values_list('codename', flat=True))


def can_access_configuration(grants):
    return ACCESS_CONFIGURATION in grants


def can_use_configuration_feature(grants, feature):
    return can_access_configuration(grants) and feature in FEATURE_PERMISSIONS and feature in grants and (
        feature != MANAGE_POINTS or VIEW_POINTS in grants
    )


def configuration_feature(feature):
    """Declare a view's requirement for ConfigurationMiddleware."""
    if feature not in FEATURE_PERMISSIONS:
        raise ValueError(f'Unknown configuration feature: {feature}')

    def decorate(view):
        view.configuration_feature = feature
        return view

    return decorate
