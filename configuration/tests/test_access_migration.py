from unittest import skipIf

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TransactionTestCase

from accounts.models import User
from audit.models import AuditEvent
from core.roles import ROLE_STAFF_ADMIN



from contextlib import contextmanager
from uuid import uuid4

from django.db import connections
from django.db.migrations.executor import MigrationExecutor


@contextmanager
def historical_configuration_database():
    """Exercise older migrations without rolling back the immutable ledger."""
    original = connections['default']
    isolated = original.copy()
    schema = 'test_history_' + uuid4().hex
    if isolated.vendor == 'sqlite':
        isolated.settings_dict['NAME'] = ':memory:'
    connections['default'] = isolated
    try:
        if isolated.vendor == 'postgresql':
            with isolated.cursor() as cursor:
                cursor.execute(f'CREATE SCHEMA "{schema}"')
                cursor.execute(f'SET search_path TO "{schema}"')
        executor = MigrationExecutor(isolated)
        targets = [(app, {'configuration': '0003_individual_access', 'points': '0001_initial'}.get(app, name))
                   for app, name in executor.loader.graph.leaf_nodes()]
        executor.migrate(targets)
        yield
    finally:
        connections['default'] = original
        if isolated.vendor == 'postgresql':
            with isolated.cursor() as cursor:
                cursor.execute('SET search_path TO public')
                cursor.execute(f'DROP SCHEMA "{schema}" CASCADE')
        isolated.close()


@skipIf(getattr(settings, 'MIGRATION_MODULES', {}).get('configuration', True) is None,
        'Run with tenetrueca.test_migration_settings to exercise migration artifacts')
class IndividualAccessMigrationTests(TransactionTestCase):
    def permissions(self):
        return Permission.objects.filter(content_type__app_label='configuration',
                                         codename__in=('access_configuration', 'manage_email_configuration'))

    def test_clean_install(self):
        self.assertEqual(self.permissions().count(), 2)
        self.assertFalse(Group.objects.filter(permissions__in=self.permissions()).exists())
        self.assertFalse(User.objects.filter(user_permissions__in=self.permissions()).exists())

    @historical_configuration_database()
    def test_upgrade_repeat_and_rollback(self):
        def migrate(target):
            call_command('migrate', 'configuration', target, verbosity=0, interactive=False)

        migrate('0002')

        self.assertFalse(self.permissions().filter(codename='access_configuration').exists())
        email = self.permissions().get(codename='manage_email_configuration')
        admins = Group.objects.get(name=ROLE_STAFF_ADMIN)
        custom = Group.objects.create(name='Former authorized group')
        admins.permissions.add(email)
        custom.permissions.add(email)
        unrelated = Permission.objects.get(content_type__app_label='configuration', codename='view_emailconfiguration')
        custom.permissions.add(unrelated)
        selected = User.objects.create_user('existing@example.test', is_staff=True, account_status='active')
        selected.groups.add(admins)
        citizen = User.objects.create_user('legacy@example.test')
        for account in (selected, citizen):
            User.user_permissions.through.objects.create(user=account, permission=email)
        migrate('0003')
        self.assertEqual(self.permissions().count(), 2)
        self.assertFalse(Group.objects.filter(permissions__in=self.permissions()).exists())
        self.assertTrue(custom.permissions.filter(pk=unrelated.pk).exists())
        self.assertEqual(list(selected.user_permissions.values_list('codename', flat=True)), [email.codename])
        self.assertFalse(citizen.user_permissions.exists())
        self.assertTrue(AuditEvent.objects.filter(entity_id=str(citizen.pk), source='automatic',
                                                  metadata__reason='migration').exists())
        migrate('0003')
        self.assertFalse(Group.objects.filter(permissions__in=self.permissions()).exists())
        self.assertFalse(User.objects.filter(user_permissions__codename='access_configuration').exists())
        selected.user_permissions.add(self.permissions().get(codename='access_configuration'))
        migrate('0002')
        self.assertFalse(self.permissions().filter(codename='access_configuration').exists())
        self.assertTrue(selected.user_permissions.filter(pk=email.pk).exists())
