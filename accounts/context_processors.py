from django.conf import settings

from core.permissions import (
    allowed_reception_centers,
    operational_scope,
    user_can_access_backoffice,
    user_can_manage_staff,
    user_can_manage_users,
    user_can_moderate,
)
from configuration.permissions import MANAGE_EMAIL, MANAGE_POINTS, VIEW_POINTS, can_use_configuration_feature, direct_configuration_grants
from faq.permissions import user_can_manage_faq
from locations.permissions import user_can_manage_centers
from backoffice.center_filter import get_admin_center_filter


def authentication_capabilities(request):
    return {
        'local_auth_enabled': settings.AUTH_PROVIDER == 'local',
        'magic_login_enabled': settings.MAGIC_LOGIN_ENABLED,
    }


def staff_capabilities(request):
    scope = operational_scope(request.user)
    grants = direct_configuration_grants(request.user)
    can_moderate = user_can_moderate(request.user)
    centers = allowed_reception_centers(request.user)
    can_receive = centers.exists()
    center_filter = get_admin_center_filter(request)
    return {
        'can_moderate_publications': can_moderate,
        'can_receive_objects': can_receive,
        'can_manage_users': user_can_manage_users(request.user),
        'can_manage_staff': user_can_manage_staff(request.user),
        'can_view_point_rules': can_use_configuration_feature(grants, VIEW_POINTS),
        'can_manage_point_rules': can_use_configuration_feature(grants, MANAGE_POINTS),
        'can_manage_email_configuration': can_use_configuration_feature(grants, MANAGE_EMAIL),
        'can_manage_faq': user_can_manage_faq(request.user),
        'can_manage_centers': user_can_manage_centers(request.user),
        'is_operations_staff': user_can_access_backoffice(request.user),
        'staff_centers': centers,
        'is_backoffice_administrator': scope.is_administrator,
        'is_backoffice_manager': scope.is_manager,
        'operational_center': scope.center,
        'admin_center_filter': center_filter,
    }
