from django.urls import path
from locations import views

app_name = 'locations'
urlpatterns = [
    path('', views.manage_list, name='manage_list'),
    path('nuevo/', views.create, name='create'),
    path('<int:pk>/editar/', views.edit, name='edit'),
]

from locations import archive_views

urlpatterns += [
    path('historico/', archive_views.history, name='history'),
    path('<int:pk>/archivar/', archive_views.wizard, name='wizard'),
    path('historico/<int:pk>/', archive_views.archive_detail, name='archive_detail'),
    path('historico/<int:pk>/informe/', archive_views.archive_report, name='archive_report'),
]
