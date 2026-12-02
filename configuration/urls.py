from django.urls import path

from configuration import point_views, views


app_name = 'configuration'

urlpatterns = [
    path('reglas-puntos/', point_views.overview, name='point_rules'),
    path('reglas-puntos/<slug:key>/historial/', point_views.history, name='point_history'),
    path('reglas-puntos/<slug:key>/modificar/', point_views.edit, name='point_edit'),
    path('correo-electronico/', views.email_configuration, name='email'),
    path(
        'correo-electronico/restablecer/',
        views.reset_email_configuration,
        name='email_reset',
    ),
    path(
        'correo-electronico/probar/',
        views.test_email_configuration,
        name='email_test',
    ),
]
