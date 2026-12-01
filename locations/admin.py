from django.contrib import admin

from locations.models import RecyclingCenter


@admin.register(RecyclingCenter)
class RecyclingCenterAdmin(admin.ModelAdmin):
    list_display = ('name', 'operational_status', 'show_on_public_map', 'is_active', 'phone', 'email')
    list_filter = ('operational_status', 'show_on_public_map', 'is_active')
    search_fields = ('name', 'address')
    prepopulated_fields = {'slug': ('name',)}

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.archived_at) and super().has_change_permission(request, obj)

    def get_search_results(self, request, queryset, search_term):
        if request.resolver_match and request.resolver_match.url_name == 'autocomplete':
            queryset = queryset.filter(archived_at=None)
        return super().get_search_results(request, queryset, search_term)
