from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import Resolver404, resolve

from configuration.lifecycle import audit_actor
from configuration.permissions import can_use_configuration_feature, direct_configuration_grants


class ConfigurationMiddleware:
    """Authorize before backoffice redirects and attribute permission changes to the actor."""

    def __init__(self, get_response):
        self.get_response = get_response

    def process_exception(self, request, exception):
        from configuration.point_rules import InvalidPointRule
        from django.http import HttpResponse
        if isinstance(exception, InvalidPointRule):
            return HttpResponse(exception.messages[0], status=503, content_type='text/plain; charset=utf-8')

    def __call__(self, request):
        try:
            match = resolve(request.path_info, getattr(request, 'urlconf', None))
        except Resolver404:
            match = None
        if match:
            feature = getattr(match.func, 'configuration_feature', None)
            if 'configuration' in match.namespaces or feature is not None:
                if not request.user.is_authenticated:
                    return redirect_to_login(request.get_full_path())
                if not can_use_configuration_feature(direct_configuration_grants(request.user), feature):
                    raise PermissionDenied

        token = audit_actor.set(request.user)
        try:
            return self.get_response(request)
        finally:
            audit_actor.reset(token)
