from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest import skipIf
from unittest.mock import patch

from django.conf import settings

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from accounts.models import RegistrationVerificationToken, User
from accounts.services.registration import InvalidRegistrationToken, RegistrationService
from audit.models import AuditEvent
from chatbot.knowledge import KnowledgeService
from configuration.models import FunctionalRule
from configuration.permissions import ACCESS_CONFIGURATION, MANAGE_POINTS, VIEW_POINTS
from configuration.point_rules import REGISTRATION, change_amount, current_version
from core.roles import ROLE_STAFF_ADMIN
from points.models import PointMovement
from points.services import award_registration_points, points_balance


def administrator(email='admin-rules@example.test'):
    user = User.objects.create_user(email=email, is_staff=True, account_status='active')
    user.groups.add(Group.objects.get_or_create(name=ROLE_STAFF_ADMIN)[0])
    return user


def grant(user, *codes):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label='configuration', codename__in=codes))


def editor():
    actor = administrator()
    grant(actor, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
    return actor


def change(actor, value, version):
    return change_amount(REGISTRATION, expected_version=version, value=value, reason='Decisión del programa', actor=actor)


def pending():
    user = User.objects.create_user(email='pending@example.test', is_active=False,
                                   account_status='pending', consent_accepted_at=timezone.now())
    RegistrationVerificationToken.objects.create(user=user, token_hash=RegistrationService.hash_token('token'),
                                                expires_at=timezone.now() + timedelta(hours=1))
    return user


class RuleWorkflowTests(TestCase):
    def setUp(self):
        self.admin = administrator()
        self.current = current_version(REGISTRATION)
        self.index = reverse('configuration:point_rules')
        self.edit = reverse('configuration:point_edit', args=[REGISTRATION.key])
        self.history = reverse('configuration:point_history', args=[REGISTRATION.key])
        self.client.force_login(self.admin)

    def test_permission_matrix_grants_revocation_and_movement_privacy(self):
        for codes, expected in [([], 403), ([ACCESS_CONFIGURATION], 403), ([VIEW_POINTS], 200)]:
            grant(self.admin, *codes)
            self.assertEqual(self.client.get(self.index).status_code, expected)
        self.assertEqual(self.client.get(self.history).status_code, 200)
        self.assertEqual(self.client.post(self.edit, {}).status_code, 403)
        grant(self.admin, MANAGE_POINTS)
        self.assertEqual(self.client.get(self.edit).status_code, 200)
        self.assertNotContains(self.client.get(self.index), reverse('admin:points_pointmovement_changelist'))
        self.assertEqual(self.client.get(reverse('admin:points_pointmovement_changelist')).status_code, 403)
        self.admin.user_permissions.add(Permission.objects.get(codename='view_pointmovement'))
        self.assertContains(self.client.get(self.index), reverse('admin:points_pointmovement_changelist'))
        self.assertEqual(self.client.get(reverse('admin:points_pointmovement_changelist'),
            {'rule_version__id__exact': self.current.pk}).status_code, 200)
        self.admin.user_permissions.remove(Permission.objects.get(codename=VIEW_POINTS))
        self.assertEqual(self.client.get(self.edit).status_code, 403)
        self.assertEqual(self.client.get(self.index).status_code, 403)

    def test_version_restoration_noop_history_and_actual_welcome_message(self):
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        for amount, reason in [('0','why'), ('-4','why'), ('32768','why'), ('3.5','why'), ('150',' ')]:
            self.assertEqual(self.client.post(self.edit, {'version': self.current.version,
                'value': amount, 'reason': reason}).status_code, 400)
        post = {'version': self.current.version, 'value': 100, 'reason': 'Confirmación'}
        self.assertEqual(self.client.post(self.edit, post).status_code, 302)
        self.assertEqual(current_version(REGISTRATION).pk, self.current.pk)
        post['value'] = 150
        self.assertEqual(self.client.post(self.edit, post).status_code, 302)
        self.assertEqual(self.client.post(self.edit, post).status_code, 409)
        new = current_version(REGISTRATION)
        self.current.refresh_from_db()
        self.assertEqual(new.effective_from, self.current.effective_to)
        self.assertEqual(new.changed_by_id, self.admin.pk)
        self.assertEqual(AuditEvent.objects.get(action='points.rule.changed').metadata['reason'], 'Confirmación')
        self.client.logout()
        self.assertContains(self.client.get(reverse('register'), HTTP_ACCEPT_LANGUAGE='en'), '150 welcome points')
        user = pending()
        self.assertFalse(user.point_movements.exists())
        result = self.client.post(reverse('registration-activate', args=['token']),
            {'new_password1': 'Welcome-complete-2026', 'new_password2': 'Welcome-complete-2026'},
            HTTP_ACCEPT_LANGUAGE='en', follow=True)
        from django.contrib.messages import get_messages
        self.assertIn('150 welcome points', ' '.join(str(m) for m in get_messages(result.wsgi_request)))
        movement = user.point_movements.get()
        self.assertEqual((movement.amount, movement.rule_version_id), (150, new.pk))
        restored = change(self.admin, 100, new.version)
        self.assertEqual(restored.version, new.version + 1)
        self.assertEqual(award_registration_points(user=user), (movement, False))
        self.assertEqual(points_balance(user), 150)

    def test_welcome_message_uses_receipt_after_another_rule_change(self):
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        self.client.logout()
        user = pending()
        complete = RegistrationService.complete

        def finish(**kwargs):
            result = complete(**kwargs)
            change(self.admin, 150, self.current.version)
            return result

        with patch('accounts.views.RegistrationService.complete', side_effect=finish):
            response = self.client.post(reverse('registration-activate', args=['token']),
                {'new_password1': 'Welcome-complete-2026', 'new_password2': 'Welcome-complete-2026'}, follow=True)
        from django.contrib.messages import get_messages
        self.assertIn('100 puntos de bienvenida', ' '.join(str(m) for m in get_messages(response.wsgi_request)))
        self.assertEqual(points_balance(user), 100)
        from locations.models import RecyclingCenter
        user.refresh_from_db()
        user.is_active = False
        user.save(update_fields=['is_active'])
        user.set_password('Changed-secret-2026')
        user.is_active = True
        user.habitual_recycling_center = RecyclingCenter.objects.create(name='Centro de prueba', slug='welcome-center')
        user.save()
        self.assertEqual(user.point_movements.count(), 1)
        self.assertEqual(points_balance(user), 100)

    def test_missing_rule_and_audit_failure_roll_back_operations(self):
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        user = pending()
        with patch('points.services.AuditEvent.objects.create', side_effect=DatabaseError('audit unavailable')):
            with self.assertRaises(ValidationError):
                RegistrationService.complete(raw_token='token', password='Welcome-complete-2026')
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertFalse(user.point_movements.exists())
        self.assertFalse(user.groups.exists())
        self.assertIsNone(RegistrationVerificationToken.objects.get(user=user).used_at)
        with patch('configuration.point_rules.AuditEvent.objects.create', side_effect=DatabaseError('audit unavailable')):
            with self.assertRaises(ValidationError):
                change(self.admin, 150, self.current.version)
        self.assertEqual(current_version(REGISTRATION).pk, self.current.pk)
        for rows in ([], [self.current, self.current]):
            with patch('configuration.point_rules.FunctionalRule.objects.filter', return_value=rows):
                with self.assertLogs('configuration.point_rules', level='ERROR'), self.assertRaises(ValidationError):
                    RegistrationService.complete(raw_token='token', password='Welcome-complete-2026')
        self.assertFalse(user.point_movements.exists())

    def test_existing_accounts_cannot_claim_a_public_bonus(self):
        user = pending()
        for fields in ({'is_staff': True}, {'is_superuser': True}, {'auth_source': 'external'},
                       {'external_auth_id': 'imported'}, {'reconciled_from_user_id': self.admin.pk}):
            with self.subTest(fields=fields), transaction.atomic():
                User.objects.filter(pk=user.pk).update(**fields)
                with self.assertRaises(InvalidRegistrationToken):
                    RegistrationService.complete(raw_token='token', password='Welcome-complete-2026')
                self.assertFalse(user.point_movements.exists())
                transaction.set_rollback(True)
        manual = User.objects.create_user(email='manual@example.test', is_active=False, account_status='pending')
        self.assertFalse(RegistrationService._is_pending_public_user(manual))
        self.assertFalse(self.admin.point_movements.exists())

    def test_chatbot_editorial_projection_matches_database_in_both_languages(self):
        import json
        from chatbot.knowledge.full_faq import load_snapshot
        from chatbot.knowledge.reviewed_faq import reviewed_answer
        from configuration.point_content import POINTS_TEMPLATE, POINTS_TITLE
        from faq.models import FAQ
        faq = FAQ.objects.create(question=POINTS_TITLE, answer=POINTS_TEMPLATE.format(registration=100, delivery=100, pickup=50))
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        change(self.admin, 175, self.current.version)
        for language, phrase in [('es', '175 puntos'), ('en', '175 points')]:
            bundle = load_snapshot(language)
            self.assertIn('175 puntos', json.loads(bundle.context)[0]['text'])
            self.assertIn(phrase, reviewed_answer('registration_points', bundle.fragments, language)[0])
        faq.refresh_from_db()
        self.assertNotIn('175', faq.answer)
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS)
        self.assertContains(self.client.get(self.index), POINTS_TITLE)
        self.assertContains(self.client.get(self.history, HTTP_ACCEPT_LANGUAGE='en'), 'Historical')
        faq.delete()
        self.assertEqual(KnowledgeService().retrieve('registro puntos').rules[0].value, 175)

    def test_missing_editorial_faq_uses_live_rules_without_a_provider(self):
        from chatbot.answering import ConversationAnswerer
        from configuration.point_rules import PICKUP
        from django.test import override_settings
        from unittest.mock import Mock
        grant(self.admin, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        change_amount(PICKUP, expected_version=current_version(PICKUP).version, value=73,
                      reason='Coste vigente', actor=self.admin)
        for mode in ('full_faq', 'extractive'):
            with self.subTest(mode=mode), override_settings(CHATBOT_GENERATION_MODE=mode):
                provider = Mock()
                reply = ConversationAnswerer().answer('¿Cuántos puntos cuesta recoger un artículo?',
                                                       language='es', provider_factory=provider)
                self.assertIn('73 puntos', reply.text)
                self.assertEqual(reply.references[0].source_type, 'business_rule')
                provider.assert_not_called()

    def test_technical_admin_cannot_edit_protected_rule_or_forge_key(self):
        tech = User.objects.create_superuser('tech@example.test')
        self.client.force_login(tech)
        url = reverse('admin:configuration_functionalrule_change', args=[self.current.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertNotContains(self.client.get(reverse('admin:configuration_functionalrule_changelist')), REGISTRATION.key)


@skipUnlessDBFeature('has_select_for_update')
class RuleConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.actor = administrator()
        grant(self.actor, ACCESS_CONFIGURATION, VIEW_POINTS, MANAGE_POINTS)
        self.current = current_version(REGISTRATION)
        self.user = pending()

    @staticmethod
    def run_worker(call):
        close_old_connections()
        try:
            return call()
        finally:
            close_old_connections()

    def race(self, call):
        start = Barrier(2)
        def worker(_):
            def run():
                start.wait(timeout=8)
                try:
                    return call()
                except (InvalidRegistrationToken, ValidationError):
                    return 'rejected'
            return self.run_worker(run)
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(worker, range(2)))

    def test_simultaneous_activations(self):
        def activate():
            RegistrationService.complete(raw_token='token', password='Welcome-complete-2026')
            return 'activated'
        self.assertCountEqual(self.race(activate), ['activated', 'rejected'])
        self.assertEqual(list(self.user.point_movements.values_list('amount', flat=True)), [100])
        self.assertEqual(AuditEvent.objects.filter(action='points.movement.created').count(), 1)

    def test_simultaneous_edits(self):
        def edit():
            change(self.actor, 150, self.current.version)
            return 'changed'
        self.assertCountEqual(self.race(edit), ['changed', 'rejected'])
        self.assertEqual(AuditEvent.objects.filter(action='points.rule.changed').count(), 1)

    def test_rule_change_racing_with_credit_pins_version(self):
        entered, editor_locked = Event(), Event()
        from configuration.point_rules import lock_rule
        from points.services import create_point_movement
        def credit():
            with transaction.atomic():
                movement, _ = create_point_movement(user=self.user, actor=self.actor,
                    reason='registration', reference=f'account-registration:{self.user.pk}')
                entered.set()
                self.assertTrue(editor_locked.wait(timeout=8))
                return movement.pk
        def wait_for_rule(rule, **kwargs):
            editor_locked.set()
            return lock_rule(rule, **kwargs)

        with patch('configuration.point_rules.lock_rule', side_effect=wait_for_rule), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.run_worker, credit)
            self.assertTrue(entered.wait(timeout=8))
            edited = pool.submit(self.run_worker, lambda: change(self.actor, 175, self.current.version))
            movement = PointMovement.objects.get(pk=first.result(timeout=8))
            new = edited.result(timeout=8)
        self.assertEqual((movement.amount, movement.rule_version_id), (100, self.current.pk))
        self.assertLessEqual(movement.created_at, new.effective_from)
        second, _ = award_registration_points(user=self.actor)
        self.assertEqual((second.amount, second.rule_version_id), (175, new.pk))

    def test_database_rejects_history_mutation_gaps_overlap_and_wrong_movement(self):
        changed = change(self.actor, 120, self.current.version)
        movement, _ = award_registration_points(user=self.user)
        for sql, params in [
            ('UPDATE configuration_functionalrule SET value=%s WHERE id=%s', ['125', self.current.pk]),
            ('DELETE FROM configuration_functionalrule WHERE id=%s', [self.current.pk]),
            ('UPDATE configuration_functionalrule SET effective_to=now(),is_active=false WHERE id=%s', [changed.pk]),
            ('UPDATE points_pointmovement SET amount=125 WHERE id=%s', [movement.pk]),
        ]:
            with self.subTest(sql=sql), self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, params)
        with self.assertRaises(DatabaseError), transaction.atomic():
            FunctionalRule.objects.create(key=REGISTRATION.key, name='duplicate', version=99, value=120,
                value_type='integer', origin='backoffice', change_reason='overlap', changed_by=self.actor)
        with self.assertRaises(DatabaseError), transaction.atomic():
            PointMovement.objects.create(user=self.actor, reason='registration', amount=100,
                reference='wrong-version', rule_version=changed)



@skipIf(settings.MIGRATION_MODULES.get('configuration', True) is None, 'Requires historical migration files')
class PointRuleUpgradeTests(TransactionTestCase):
    def test_populated_database_retains_balances_versions_and_initial_grants(self):
        from django.core.management import call_command
        from django.db.migrations.executor import MigrationExecutor
        from importlib import import_module
        from configuration.tests.test_access_migration import historical_configuration_database
        with historical_configuration_database():
            old = MigrationExecutor(connection).loader.project_state([
                ('configuration', '0003_individual_access'), ('points', '0001_initial'),
                ('accounts', '0007_inclusive_labels')]).apps
            LegacyRule = old.get_model('configuration', 'FunctionalRule')
            LegacyMovement = old.get_model('points', 'PointMovement')
            member = administrator('upgrade-admin@example.test')
            citizen = User.objects.create_user('existing-citizen@example.test')
            for key, amount in [('puntos-registro', 20), ('puntos-deposito-base', 10), ('coste-recogida-base', 5)]:
                LegacyRule.objects.create(key=key, name=key, value_type='integer', value=amount)
            legacy = LegacyMovement.objects.create(user_id=citizen.pk, amount=100, reason='registration',
                                                   reference=f'account-registration:{citizen.pk}')
            call_command('migrate', verbosity=0)
            conserved = PointMovement.objects.get(pk=legacy.pk)
            self.assertEqual((conserved.amount, conserved.rule_version_id, conserved.created_at),
                             (100, None, legacy.created_at))
            self.assertEqual((current_version(REGISTRATION).value, current_version(REGISTRATION).version), (100, 2))
            self.assertEqual(FunctionalRule.objects.get(key=REGISTRATION.key, version=1).value, 20)
            self.assertEqual(member.user_permissions.filter(codename__in=[VIEW_POINTS, MANAGE_POINTS]).count(), 2)
            self.assertFalse(member.point_movements.exists())
            grant(member, ACCESS_CONFIGURATION)
            new = change(member, 150, 2)
            member.user_permissions.remove(Permission.objects.get(codename=MANAGE_POINTS))
            newcomer = administrator('later@example.test')
            migration = import_module('configuration.migrations.0004_point_rules')
            from django.apps import apps
            with connection.schema_editor() as editor:
                migration.initialize(apps, editor)
            call_command('seed_demo', verbosity=0)
            self.assertEqual(current_version(REGISTRATION).pk, new.pk)
            self.assertFalse(newcomer.user_permissions.exists())
            self.assertFalse(member.user_permissions.filter(codename=MANAGE_POINTS).exists())
            self.assertEqual(AuditEvent.objects.filter(action='points.permissions.initialized').count(), 1)
            self.assertEqual(PointMovement.objects.count(), 1)
            self.assertEqual(points_balance(citizen), 100)
