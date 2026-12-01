from django.contrib import admin

from operations.models import Operation


@admin.register(Operation)
class OperationAdmin(admin.ModelAdmin):
    list_display = ('reference', 'operation_type', 'status', 'reusable_object', 'destination', 'center', 'occurred_at')
    list_filter = ('operation_type', 'status', 'center')
    search_fields = ('reference', 'reusable_object__reference', 'reusable_object__title', 'actor__email')
    autocomplete_fields = ('actor', 'reusable_object', 'center')
    date_hierarchy = 'occurred_at'
    list_select_related = ('reusable_object', 'center')

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.center.archived_at) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not (obj and obj.center.archived_at) and super().has_delete_permission(request, obj)

    @admin.display(description='Destino de la entrega')
    def destination(self, operation):
        if operation.operation_type == Operation.Type.DEPOSIT:
            return operation.reusable_object.get_receipt_destination_display()
        return None
