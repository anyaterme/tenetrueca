from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from accounts.models import User
from audit.models import AuditEvent
from configuration.permissions import ACCESS_CONFIGURATION, MANAGE_EMAIL, configuration_permissions
from core.roles import ROLE_STAFF_ADMIN, ROLE_STAFF_MANAGER


COMMAND = 'initialize_configuration_access'
MIGRATION = {'app': 'configuration', 'name': '0003_individual_access'}


def run_command(*args):
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


def account(name, group=None, **fields):
    fields = {'is_active': True, 'is_staff': True, 'account_status': User.AccountStatus.ACTIVE, **fields}
    user = User.objects.create_user(f'{name}@example.test', **fields)
    if group is not None:
        user.groups.add(group)
    return user


class ConfigurationInitializationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # The standard SQLite test settings sync models without applying project migrations.
        MigrationRecorder(connection).migration_qs.get_or_create(**MIGRATION)
        cls.role = Group.objects.get(name=ROLE_STAFF_ADMIN)
        cls.admin = account('admin', cls.role)
        cls.general = configuration_permissions().get(codename=ACCESS_CONFIGURATION)
        cls.email = configuration_permissions().get(codename=MANAGE_EMAIL)

    def test_preview_and_default_are_read_only_and_apply_requires_matching_count(self):
        for args in ((), ('--dry-run',)):
            output = run_command(*args)
            self.assertIn(f'Cuenta {self.admin.pk}', output)
            self.assertIn('Concesiones pendientes: 2', output)
            self.assertNotIn(self.admin.email, output)
        with self.assertRaisesMessage(CommandError, 'Se esperaban 0'):
            run_command('--apply', '--expect-grants', '0')
        self.assertFalse(self.admin.user_permissions.exists())
        self.assertFalse(AuditEvent.objects.filter(action__startswith='configuration.').exists())
        run_command('--apply', '--expect-grants', '2')
        self.assertEqual(self.admin.user_permissions.count(), 2)

    def test_deployment_cohort_and_audit_only_missing_direct_grants(self):
        self.admin.user_permissions.add(self.general)
        super_admin = account('super-admin', self.role, is_superuser=True)
        complete = account('complete', self.role)
        complete.user_permissions.add(self.general, self.email)
        excluded = [
            account('manager', Group.objects.get(name=ROLE_STAFF_MANAGER)),
            account('super-only', is_superuser=True), account('staff'),
            account('citizen', is_staff=False), account('outside-team', self.role, is_staff=False),
            account('inactive', self.role, is_active=False),
            account('suspended', self.role, account_status=User.AccountStatus.SUSPENDED),
        ]
        previous = AuditEvent.objects.latest('pk').pk
        run_command('--apply')
        for user in (self.admin, super_admin, complete):
            self.assertCountEqual(user.user_permissions.all(), [self.general, self.email])
        for user in excluded:
            self.assertFalse(user.user_permissions.exists())
        self.assertFalse(Group.objects.filter(permissions__in=[self.general, self.email]).exists())
        events = AuditEvent.objects.filter(pk__gt=previous, action='configuration.permission.granted')
        self.assertCountEqual(events.values_list('entity_id', 'metadata__permission', 'source'), [
            (str(self.admin.pk), 'configuration.' + MANAGE_EMAIL, 'manual'),
            (str(super_admin.pk), 'configuration.' + ACCESS_CONFIGURATION, 'manual'),
            (str(super_admin.pk), 'configuration.' + MANAGE_EMAIL, 'manual'),
        ])
        seal = AuditEvent.objects.get(action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED)
        self.assertEqual(seal.metadata, {'eligible_accounts': 3, 'new_grants': 3})
        self.assertEqual(seal.source, COMMAND)

    def test_completed_run_preserves_revocations_and_excludes_later_administrators(self):
        run_command('--apply')
        self.admin.user_permissions.remove(self.email)
        later = account('later', self.role)
        events_before = AuditEvent.objects.count()
        for mode in ('--dry-run', '--apply'):
            self.assertIn('ya cerrada', run_command(mode))
        self.assertQuerySetEqual(self.admin.user_permissions.all(), [self.general])
        self.assertFalse(later.user_permissions.exists())
        self.assertEqual(AuditEvent.objects.count(), events_before)

    def test_existing_manual_initialization_can_be_sealed_without_changing_grants(self):
        self.admin.user_permissions.add(self.general, self.email)
        through = User.user_permissions.through
        before = list(through.objects.order_by('pk').values_list())
        run_command('--apply', '--expect-grants', '0')
        self.assertEqual(list(through.objects.order_by('pk').values_list()), before)
        self.assertEqual(AuditEvent.objects.filter(action='configuration.permission.granted').count(), 2)
        self.assertEqual(AuditEvent.objects.get(action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED)
                         .metadata['new_grants'], 0)
        self.admin.user_permissions.clear()
        run_command('--apply')
        self.assertFalse(self.admin.user_permissions.exists())

    def test_empty_deployment_stays_closed_for_the_first_new_administrator(self):
        self.admin.groups.remove(self.role)
        run_command('--apply', '--expect-grants', '0')
        self.admin.groups.add(self.role)
        self.assertIn('ya cerrada', run_command('--apply'))
        self.assertFalse(self.admin.user_permissions.exists())

    def test_missing_migration_or_group_assignments_stop_before_writes(self):
        self.role.permissions.add(self.email)
        with self.assertRaisesMessage(CommandError, 'asignados a grupos'):
            run_command('--apply')
        self.assertTrue(self.role.permissions.filter(pk=self.email.pk).exists())
        MigrationRecorder(connection).migration_qs.filter(**MIGRATION).delete()
        with self.assertRaisesMessage(CommandError, '0003_individual_access'):
            run_command('--apply')
        self.assertFalse(AuditEvent.objects.filter(action__startswith='configuration.').exists())
        self.assertFalse(self.admin.user_permissions.exists())

    def test_failure_rolls_back_both_grants_and_audit_and_allows_retry(self):
        # Per-grant signals use the database alias. Fail when saving the final completion event.
        with patch.object(AuditEvent.objects, 'create', side_effect=RuntimeError('seal failure')):
            with self.assertRaisesMessage(RuntimeError, 'seal failure'):
                run_command('--apply')
        self.assertFalse(AuditEvent.objects.filter(action__startswith='configuration.').exists())
        self.assertFalse(self.admin.user_permissions.exists())
        run_command('--apply')
        self.assertEqual(self.admin.user_permissions.count(), 2)

    def test_native_admin_protects_completion_from_single_and_bulk_deletion(self):
        run_command('--apply')
        seal = AuditEvent.objects.get(action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED)
        other = AuditEvent.objects.filter(action='configuration.permission.granted').first()
        self.client.force_login(User.objects.create_superuser('technical@example.test'))
        delete = reverse('admin:audit_auditevent_delete', args=[seal.pk])
        self.assertEqual(self.client.post(delete, {'post': 'yes'}).status_code, 403)
        response = self.client.post(reverse('admin:audit_auditevent_changelist'), {
            'action': 'delete_selected', '_selected_action': [seal.pk, other.pk], 'post': 'yes',
        })
        self.assertEqual(response.status_code, 403)
        self.assertTrue(AuditEvent.objects.filter(pk=seal.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=other.pk).exists())


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locks')
class ConcurrentConfigurationInitializationTests(TransactionTestCase):
    def test_two_deployments_commit_only_one_initialization(self):
        MigrationRecorder(connection).migration_qs.get_or_create(**MIGRATION)
        admin = account('concurrent', Group.objects.get(name=ROLE_STAFF_ADMIN))
        start = Barrier(2)

        def apply():
            try:
                start.wait(timeout=10)
                return run_command('--apply')
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = [pool.submit(apply) for _ in range(2)]
            outputs = [run.result(timeout=20) for run in runs]
        self.assertEqual(sum('ya cerrada' in output for output in outputs), 1)
        self.assertEqual(admin.user_permissions.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action='configuration.permission.granted').count(), 2)
