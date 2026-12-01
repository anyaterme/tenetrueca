from django.contrib import admin

from catalog.models import Category, ReusableObject, Tag


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'destination', 'parent', 'slug', 'is_active', 'sort_order')
    list_editable = ('is_active', 'sort_order')
    list_filter = ('is_active', 'parent')
    search_fields = ('name', 'slug', 'description')
    prepopulated_fields = {'slug': ('name',)}
    autocomplete_fields = ('parent',)
    ordering = ('sort_order', 'name')

    def get_readonly_fields(self, request, obj=None):
        return ('destination',) if obj else ()


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active')
    list_editable = ('is_active',)
    list_filter = ('is_active',)
    search_fields = ('name', 'slug')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(ReusableObject)
class ReusableObjectAdmin(admin.ModelAdmin):
    list_display = ('reference', 'title', 'category', 'receipt_destination', 'condition', 'status', 'center', 'points_cost')
    list_filter = ('status', 'condition', 'category', 'center')
    search_fields = ('reference', 'title', 'description', 'owner__email')
    autocomplete_fields = ('owner', 'center', 'category_node', 'publication', 'validated_by')
    readonly_fields = ('receipt_destination',)
    filter_horizontal = ('tags',)

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.center.archived_at) and super().has_change_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.receipt_destination == 'recycling':
            return (*self.readonly_fields, 'status', 'center')
        return self.readonly_fields
