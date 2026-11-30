from django.apps import AppConfig


class ConfigurationConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'configuration'
    verbose_name = 'Configuracion funcional'

    def ready(self):
        from configuration import lifecycle  # noqa: F401 (register model signals)
