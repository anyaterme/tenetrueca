from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from points.models import PointMovement


@admin.register(PointMovement)
class PointMovementAdmin(admin.ModelAdmin):
    list_display = ('user', 'amount', 'reason', 'applied_version', 'reference', 'created_at')
    list_select_related = ('user', 'rule_version')
    list_filter = ('reason', ('rule_version', admin.RelatedOnlyFieldListFilter))

    @admin.display(description=_('Versión de la regla'), ordering='rule_version__version')
    def applied_version(self, movement):
        return movement.rule_version or _('Anterior al versionado')

    search_fields = ('user__email', 'reference')
    readonly_fields = ('user', 'amount', 'reason', 'reference', 'operation', 'applied_version', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
