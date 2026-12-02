from django.conf import settings
from django.shortcuts import redirect
from django.urls import Resolver404, resolve
from django.utils import translation
from django.utils.cache import patch_vary_headers


class RequestLanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = translation.get_language()
        if request.headers.get('Accept-Language') or settings.LANGUAGE_COOKIE_NAME in request.COOKIES:
            language = translation.get_language_from_request(request)
        with translation.override(language):
            request.LANGUAGE_CODE = translation.get_language()
            response = self.get_response(request)
            response.headers.setdefault('Content-Language', request.LANGUAGE_CODE)
            patch_vary_headers(response, ('Accept-Language', 'Cookie'))
            return response


class ForcePasswordChangeMiddleware:
    exempt_url_names = {'password-change', 'logout'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        must_change_local_password = (
            user
            and user.is_authenticated
            and user.must_change_password
            and settings.AUTH_PROVIDER == 'local'
            and user.auth_source == 'local'
        )
        if must_change_local_password:
            static_prefix = f'/{settings.STATIC_URL.lstrip("/")}'
            media_prefix = f'/{settings.MEDIA_URL.lstrip("/")}'
            if not request.path_info.startswith((static_prefix, media_prefix)):
                try:
                    match = resolve(request.path_info)
                except Resolver404:
                    match = None
                if match is None or match.url_name not in self.exempt_url_names:
                    return redirect('password-change')
        return self.get_response(request)


class ManagerOperationalScopeMiddleware:
    exempt_url_names = {'no_assignment', 'logout', 'password-change'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from core.permissions import operational_scope

        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            scope = operational_scope(user)
            if scope.is_manager and scope.center is None:
                static_prefix = f'/{settings.STATIC_URL.lstrip("/")}'
                media_prefix = f'/{settings.MEDIA_URL.lstrip("/")}'
                if not request.path_info.startswith((static_prefix, media_prefix)):
                    try:
                        match = resolve(request.path_info)
                    except Resolver404:
                        match = None
                    if match is None or match.url_name not in self.exempt_url_names:
                        return redirect('backoffice:no_assignment')
        return self.get_response(request)
