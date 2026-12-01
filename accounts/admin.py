from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UsernameField
from django.contrib.auth.models import Group
from django.utils.translation import gettext_lazy as _

from configuration.permissions import configuration_permissions, eligible_profile

from accounts.models import MagicLoginToken, RegistrationVerificationToken, User, UserCenterAccess


class TechnicalIdentityAdminMixin:
    """Identity writers can change credentials and promote users through groups."""

    def has_add_permission(self, request):
        return request.user.is_superuser and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_delete_permission(request, obj)


admin.site.unregister(Group)


@admin.register(Group)
class TechnicalGroupAdmin(TechnicalIdentityAdminMixin, GroupAdmin):
    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == 'permissions':
            kwargs['queryset'] = db_field.remote_field.model.objects.exclude(
                pk__in=configuration_permissions(),
            ).exclude(content_type__app_label='locations', codename='archive_recyclingcenter')
        return super().formfield_for_manytomany(db_field, request, **kwargs)


class OptionalUsernameField(UsernameField):
    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip()
        if value in self.empty_values:
            return None
        return super().to_python(value)


class TechnicalUserChangeForm(DjangoUserAdmin.form):
    class Meta(DjangoUserAdmin.form.Meta):
        field_classes = {'username': OptionalUsernameField}

    def clean(self):
        cleaned = super().clean()
        selected = cleaned.get('user_permissions')
        groups = cleaned.get('groups')
        if selected is None or groups is None:
            return cleaned
        scope = configuration_permissions()
        requested = selected.filter(pk__in=scope)
        if not requested.exists() or eligible_profile(
            active=cleaned.get('is_active'), staff=cleaned.get('is_staff'),
            status=cleaned.get('account_status'), groups=groups,
        ):
            return cleaned
        if requested.exclude(pk__in=self.instance.user_permissions.all()).exists():
            self.add_error('user_permissions', _(
                'Configuración requiere una cuenta activa del equipo con perfil Administración.'
            ))
        else:
            # A demotion/deactivation revokes previously selected grants.
            cleaned['user_permissions'] = selected.exclude(pk__in=scope)
        return cleaned


@admin.register(User)
class UserAdmin(TechnicalIdentityAdminMixin, DjangoUserAdmin):
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'habitual_recycling_center':
            from django.db.models import Q
            from locations.models import RecyclingCenter
            match = request.resolver_match
            user_id = match.kwargs.get('object_id') if match else None
            selectable = Q(archived_at=None)
            if user_id and str(user_id).isdecimal():
                selectable |= Q(habitual_users__pk=user_id)
            kwargs['queryset'] = RecyclingCenter.objects.filter(selectable).distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    form = TechnicalUserChangeForm
    ordering = ('email',)
    list_display = ('email', 'username', 'first_name', 'last_name', 'account_status', 'is_staff')
    list_filter = ('account_status', 'is_staff', 'is_superuser', 'is_active')
    search_fields = ('email', 'username', 'first_name', 'last_name', 'nif_nie')
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Datos personales', {'fields': ('username', 'first_name', 'last_name', 'nif_nie', 'phone')}),
        ('TRUEC@', {'fields': ('habitual_recycling_center', 'account_status', 'preferences')}),
        ('Autenticación y conciliación', {'fields': ('auth_source', 'external_auth_id', 'reconciled_from_user')}),
        ('Consentimientos', {'fields': ('consent_version', 'consent_accepted_at')}),
        ('Permisos', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Fechas', {'fields': ('last_login', 'date_joined', 'deactivated_at')}),
    )
    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': ('email', 'username', 'first_name', 'password1', 'password2'),
            },
        ),
    )


@admin.register(UserCenterAccess)
class UserCenterAccessAdmin(admin.ModelAdmin):
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'center':
            kwargs['queryset'] = db_field.remote_field.model.objects.filter(archived_at=None)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.center.archived_at) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.center.archived_at) and super().has_delete_permission(request, obj)

    list_display = ('user', 'center', 'role', 'is_active')
    list_filter = ('role', 'is_active', 'center')
    search_fields = ('user__email', 'center__name')


@admin.register(MagicLoginToken)
class MagicLoginTokenAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'created_at', 'expires_at', 'used_at', 'invalidated_at')
    list_filter = ('created_at', 'expires_at', 'used_at', 'invalidated_at')
    search_fields = ('user__email', 'user__username')
    readonly_fields = (
        'user',
        'token_hash',
        'created_at',
        'expires_at',
        'used_at',
        'invalidated_at',
        'requested_ip',
        'redirect_path',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(RegistrationVerificationToken)
class RegistrationVerificationTokenAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'created_at', 'expires_at', 'used_at', 'invalidated_at')
    list_filter = ('created_at', 'expires_at', 'used_at', 'invalidated_at')
    search_fields = ('user__email',)
    readonly_fields = (
        'user',
        'token_hash',
        'created_at',
        'expires_at',
        'used_at',
        'invalidated_at',
        'requested_ip',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
