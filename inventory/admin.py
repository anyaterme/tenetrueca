from django.contrib import admin

from inventory.models import ReceptionInspection


@admin.register(ReceptionInspection)
class ReceptionInspectionAdmin(admin.ModelAdmin):
    list_display = ('publication', 'decision', 'destination', 'center', 'operator', 'inspected_at')
    list_filter = ('decision', 'center', 'condition', 'inspected_at')
    search_fields = ('publication__title', 'publication__submitter__email', 'notes')
    readonly_fields = (
        'publication',
        'center',
        'operator',
        'decision',
        'condition',
        'internal_location',
        'notes',
        'inventory_item',
        'inspected_at',
    )

    @admin.display(description='Destino')
    def destination(self, inspection):
        if inspection.inventory_item_id:
            return inspection.inventory_item.get_receipt_destination_display()
        return inspection.publication.category.get_destination_display()

    list_select_related = ('inventory_item', 'publication__category', 'center', 'operator')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
