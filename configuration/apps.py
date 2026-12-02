from django.apps import AppConfig


class ConfigurationConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'configuration'
    verbose_name = 'Configuracion funcional'

    def ready(self):
        from django.conf import settings
        if getattr(settings, 'POINT_RULE_TEST_FIXTURES', False):
            from django.db.models.signals import post_migrate
            from configuration.tests.rule_fixtures import install_test_rules
            post_migrate.connect(install_test_rules, sender=self)
        from configuration import lifecycle  # noqa: F401 (register model signals)
