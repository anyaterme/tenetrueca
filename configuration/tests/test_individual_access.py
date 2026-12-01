from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.http import HttpResponse
from django.test import Client, TestCase, override_settings
from django.urls import include, path, reverse
from django.utils.translation import override

from accounts.models import User
from audit.models import AuditEvent
from configuration.models import EmailConfiguration
from configuration.permissions import (
    ACCESS_CONFIGURATION, MANAGE_EMAIL, can_access_configuration, direct_configuration_grants,
)
from core.roles import ROLE_STAFF_ADMIN, ROLE_STAFF_MANAGER


def undeclared_view(request):
    return HttpResponse('unprotected')


urlpatterns = [path('future/', include(([path('', undeclared_view)], 'configuration')))]


class IndividualAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role = Group.objects.get(name=ROLE_STAFF_ADMIN)
        cls.management = Group.objects.get(name=ROLE_STAFF_MANAGER)
        cls.general = Permission.objects.get(content_type__app_label='configuration', codename=ACCESS_CONFIGURATION)
        cls.email = Permission.objects.get(content_type__app_label='configuration', codename=MANAGE_EMAIL)
        cls.member = User.objects.create_user(
            'member@example.test', first_name='Member', is_staff=True, account_status=User.AccountStatus.ACTIVE,
        )
        cls.member.groups.add(cls.role)
        cls.technical = User.objects.create_superuser('technical@example.test', first_name='Technical')
        cls.operator = User.objects.create_user(
            'operator@example.test', first_name='Operator', is_staff=True, account_status=User.AccountStatus.ACTIVE,
        )
        cls.operator.groups.add(cls.role)

    def assign(self, user):
        user.user_permissions.add(self.general, self.email)

    def test_superuser_manages_email_access_from_team_in_an_open_session(self):
        self.client.force_login(self.technical)
        detail = reverse('backoffice:team_detail', args=[self.member.pk])
        action = reverse('backoffice:team_email_access', args=[self.member.pk])
        field = 'email_configuration_access'
        other = Permission.objects.get(content_type__app_label='accounts', codename='view_user')
        self.member.user_permissions.add(other)
        browser = Client()
        browser.force_login(self.member)
        email_page = reverse('configuration:email')
        page = self.client.get(detail)
        self.assertContains(page, action)
        self.assertFalse(page.context['email_access_form'][field].value())
        self.assertEqual(browser.get(email_page).status_code, 403)

        for _ in range(2):
            self.assertRedirects(self.client.post(action, {field: 'on'}), detail)
        self.assertTrue(self.client.get(detail).context['email_access_form'][field].value())
        self.assertEqual(browser.get(email_page).status_code, 200)
        for _ in range(2):
            self.assertRedirects(self.client.post(action, {}), detail)
        self.assertFalse(self.client.get(detail).context['email_access_form'][field].value())
        self.assertEqual(browser.get(email_page).status_code, 403)
        self.assertCountEqual(self.member.user_permissions.all(), [self.general, other])
        events = AuditEvent.objects.filter(actor=self.technical, entity_id=str(self.member.pk), source='manual')
        self.assertCountEqual(events.values_list('action', 'metadata__permission'), [
            ('configuration.permission.granted', 'configuration.' + ACCESS_CONFIGURATION),
            ('configuration.permission.granted', 'configuration.' + MANAGE_EMAIL),
            ('configuration.permission.revoked', 'configuration.' + MANAGE_EMAIL),
        ])

    def test_ordinary_team_administrator_cannot_grant_or_revoke_email_access(self):
        self.client.force_login(self.operator)
        detail = reverse('backoffice:team_detail', args=[self.member.pk])
        action = reverse('backoffice:team_email_access', args=[self.member.pk])
        page = self.client.get(detail)
        self.assertNotContains(page, 'name="email_configuration_access"')
        self.assertNotContains(page, action)
        self.assertEqual(self.client.post(action, {'email_configuration_access': 'on'}).status_code, 403)
        self.assertFalse(self.member.user_permissions.exists())
        self.assign(self.member)
        self.assertEqual(self.client.post(action, {}).status_code, 403)
        self.assertCountEqual(self.member.user_permissions.all(), [self.general, self.email])

    def test_team_email_access_requires_an_eligible_target_and_csrf_protected_post(self):
        self.client.force_login(self.technical)
        action = reverse('backoffice:team_email_access', args=[self.member.pk])
        self.assertEqual(self.client.get(action).status_code, 405)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.technical)
        self.assertEqual(browser.post(action, {'email_configuration_access': 'on'}).status_code, 403)
        self.assertFalse(self.member.user_permissions.exists())
        self.member.groups.set([self.management])
        self.operator.is_active = False
        self.operator.save(update_fields=['is_active'])
        for target in (self.member, self.operator, self.technical):
            with self.subTest(target=target.pk):
                detail = reverse('backoffice:team_detail', args=[target.pk])
                action = reverse('backoffice:team_email_access', args=[target.pk])
                self.assertNotContains(self.client.get(detail), 'name="email_configuration_access"')
                self.assertEqual(self.client.post(action, {'email_configuration_access': 'on'}).status_code, 403)
                self.assertFalse(target.user_permissions.exists())

    def test_matrix_routes_menu_and_denied_operations(self):
        cases = [
            # role, superuser, active, staff, direct general, direct email, inherited, allowed
            (None, False, True, False, True, True, False, False),
            (self.management, False, True, True, True, True, False, False),
            (self.role, False, True, True, False, False, False, False),
            (self.role, False, True, True, True, False, False, False),
            (self.role, False, True, True, False, True, False, False),
            (self.role, False, True, True, True, True, False, True),
            (self.role, False, True, True, False, False, True, False),
            (self.role, False, True, True, False, True, True, False),
            (None, True, True, True, True, True, False, False),
            (self.role, True, True, True, False, False, False, False),
            (self.role, True, True, True, True, True, False, True),
            (self.role, False, False, True, True, True, False, False),
            (self.role, False, True, False, True, True, False, False),
        ]
        settings = EmailConfiguration.objects.create(email_host='original.test')
        extra_role = Group.objects.create(name='Inherited test permissions')
        extra_role.permissions.add(self.general, self.email)
        url = reverse('configuration:email')
        operations = [
            (url, {'override_email_host': 'on', 'email_host': 'edited.test', 'password_action': 'inherit'}),
            (reverse('configuration:email_reset'), {}),
            (reverse('configuration:email_test'), {'recipient': 'recipient@example.test'}),
        ]
        for index, case in enumerate(cases):
            role, superuser, active, staff, general, email, inherited, allowed = case
            with self.subTest(case=case):
                user = User.objects.create_user(
                    f'matrix-{index}@example.test', is_staff=staff, is_superuser=superuser,
                    is_active=active, account_status=User.AccountStatus.ACTIVE,
                )
                if role:
                    user.groups.add(role)
                if inherited:
                    user.groups.add(extra_role)
                # Historical data fixture: exercise actual direct rows even for ineligible accounts.
                for grant, selected in ((self.general, general), (self.email, email)):
                    if selected:
                        User.user_permissions.through.objects.create(user=user, permission=grant)
                self.assertEqual(can_access_configuration(direct_configuration_grants(user)),
                                 bool(role == self.role and active and staff and general))
                self.client.force_login(user)
                status = 200 if allowed else (403 if active else 302)
                self.assertEqual(self.client.get(url).status_code, status)
                if role == self.role and active:
                    page = self.client.get(reverse('backoffice:dashboard'))
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual('staff-nav__configuration' in page.content.decode(), allowed)
                    self.assertEqual(url in page.content.decode(), allowed)
                if not allowed:
                    event_count = AuditEvent.objects.count()
                    for target, data in operations:
                        for headers in ({}, {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}):
                            response = self.client.post(target, data, **headers)
                            self.assertEqual(response.status_code, status)
                    settings.refresh_from_db()
                    self.assertEqual(settings.email_host, 'original.test')
                    self.assertEqual(AuditEvent.objects.count(), event_count)
                    self.assertEqual(len(mail.outbox), 0)

    def test_login_csrf_and_english_navigation(self):
        urls = [reverse('configuration:' + name) for name in ('email', 'email_reset', 'email_test')]
        for url in urls:
            self.assertRedirects(self.client.post(url), f"{reverse('login')}?next={url}")
        self.assign(self.member)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.member)
        with override('en'):
            page = client.get(reverse('backoffice:dashboard'))
            self.assertContains(page, '>Configuration<')
            self.assertContains(page, '>Email<')
        for url in urls:
            self.assertEqual(client.post(url).status_code, 403)

    @override_settings(ROOT_URLCONF=__name__)
    def test_future_view_requires_explicit_policy(self):
        self.assign(self.member)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get('/future/').status_code, 403)

    def admin_change(self, member, grants, **changes):
        data = {
            'email': member.email, 'first_name': member.first_name,
            'account_status': 'active', 'auth_source': 'local', 'is_active': 'on', 'is_staff': 'on',
            'groups': [self.role.pk], 'user_permissions': [p.pk for p in grants],
            'date_joined_0': '2026-01-01', 'date_joined_1': '12:00:00',
        }
        data.update(changes)
        return self.client.post(reverse('admin:accounts_user_change', args=[member.pk]), data)

    def test_native_admin_grant_and_revoke_in_open_session(self):
        self.client.force_login(self.technical)
        page = self.client.get(reverse('admin:accounts_user_change', args=[self.member.pk]))
        field = page.context['adminform'].form.fields['user_permissions']
        self.assertEqual(field.queryset.filter(pk__in=[self.general.pk, self.email.pk]).count(), 2)
        browser = Client()
        browser.force_login(self.member)
        url = reverse('configuration:email')
        self.assertEqual(browser.get(url).status_code, 403)
        self.assertEqual(self.admin_change(self.member, [self.general, self.email]).status_code, 302)
        self.assertEqual(browser.get(url).status_code, 200)
        self.assertEqual(self.admin_change(self.member, [self.general]).status_code, 302)
        self.assertEqual(browser.get(url).status_code, 403)
        self.assertNotContains(browser.get(reverse('backoffice:dashboard')), url)
        events = AuditEvent.objects.filter(entity_id=str(self.member.pk), source='manual', actor=self.technical)
        self.assertCountEqual(
            [(event.action, event.metadata['permission']) for event in events],
            [('configuration.permission.granted', 'configuration.' + ACCESS_CONFIGURATION),
             ('configuration.permission.granted', 'configuration.' + MANAGE_EMAIL),
             ('configuration.permission.revoked', 'configuration.' + MANAGE_EMAIL)],
        )

    def test_admin_demotion_or_deactivation_with_old_selections(self):
        self.client.force_login(self.technical)
        for changes in ({'groups': [self.management.pk]}, {'is_active': ''}, {'is_staff': ''},
                        {'account_status': User.AccountStatus.SUSPENDED}):
            with self.subTest(changes=changes):
                self.assertEqual(self.admin_change(self.member, [self.general, self.email]).status_code, 302)
                self.assertEqual(self.admin_change(self.member, [self.general, self.email], **changes).status_code, 302)
                self.assertFalse(self.member.user_permissions.exists())
                self.assertEqual(self.admin_change(self.member, []).status_code, 302)
                self.assertFalse(self.member.user_permissions.exists())
        self.assertEqual(AuditEvent.objects.filter(action='configuration.permission.revoked',
                                                   source='automatic', actor=self.technical).count(), 8)

    def test_native_admin_rejects_grant_to_ineligible_user(self):
        self.client.force_login(self.technical)
        response = self.admin_change(self.member, [self.general], groups=[self.management.pk])
        self.assertEqual(response.status_code, 200)
        self.assertIn('user_permissions', response.context['adminform'].form.errors)
        self.assertFalse(self.member.user_permissions.exists())

    def test_identity_administration_limited_to_technical_superusers(self):
        self.operator.user_permissions.add(*Permission.objects.filter(
            codename__in=['add_user', 'change_user', 'delete_user', 'add_group', 'change_group', 'delete_group'],
        ))
        self.client.force_login(self.operator)
        for target in (self.operator, self.technical, self.member):
            self.assertEqual(self.admin_change(target, [self.general, self.email]).status_code, 403)
            self.assertEqual(self.client.get(reverse('admin:auth_user_password_change', args=[target.pk])).status_code, 403)
        for url in (reverse('admin:accounts_user_add'), reverse('admin:auth_group_add'),
                    reverse('admin:auth_group_change', args=[self.role.pk])):
            self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.technical)
        group_page = self.client.get(reverse('admin:auth_group_change', args=[self.role.pk]))
        field = group_page.context['adminform'].form.fields['permissions']
        self.assertFalse(field.queryset.filter(pk__in=[self.general.pk, self.email.pk]).exists())

    def test_team_role_change_and_retirement_revoke_without_restoring(self):
        self.client.force_login(self.operator)
        detail = reverse('backoffice:team_detail', args=[self.member.pk])
        def edit(role):
            return self.client.post(detail, {
                'first_name': self.member.first_name, 'role': role,
                'user_permissions': [self.general.pk, self.email.pk], 'is_superuser': 'on',
            })
        self.assign(self.member)
        self.assertEqual(edit('administrator').status_code, 302)
        self.assertEqual(self.member.user_permissions.count(), 2)
        self.assertEqual(edit('manager').status_code, 302)
        self.assertEqual(edit('administrator').status_code, 302)
        self.assertFalse(self.member.user_permissions.exists())
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_superuser)
        for action in ('deactivate', 'remove'):
            self.assign(self.member)
            self.assertEqual(self.client.post(reverse('backoffice:team_' + action, args=[self.member.pk])).status_code, 302)
            self.assertFalse(self.member.user_permissions.exists())
            if action == 'deactivate':
                self.assertEqual(self.client.post(reverse('backoffice:team_reactivate', args=[self.member.pk])).status_code, 302)
                self.assertFalse(self.member.user_permissions.exists())
        self.assertEqual(AuditEvent.objects.filter(action='configuration.permission.revoked',
                                                   source='automatic', actor=self.operator).count(), 6)

    def test_backoffice_cannot_provision_credentials_for_privileged_accounts(self):
        self.assign(self.member)
        self.client.force_login(self.operator)
        for target in (self.technical, self.member):
            with self.subTest(target=target):
                response = self.client.post(reverse('backoffice:team_grant_existing'), {
                    'user_id': target.pk, 'role': 'administrator', 'provisioning_method': 'temporary_password',
                })
                self.assertEqual(response.status_code, 403)
                target.refresh_from_db()
                self.assertFalse(target.has_usable_password())

    def test_technical_account_requires_technical_reactivation(self):
        self.technical.is_active = False
        self.technical.save(update_fields=['is_active'])
        self.client.force_login(self.operator)
        url = reverse('backoffice:team_reactivate', args=[self.technical.pk])
        self.assertEqual(self.client.post(url).status_code, 403)
        self.technical.refresh_from_db()
        self.assertFalse(self.technical.is_active)

    def test_account_deletion_keeps_the_permission_audit(self):
        self.assign(self.member)
        self.client.force_login(self.technical)
        member_id = self.member.pk
        response = self.client.post(reverse('admin:accounts_user_delete', args=[member_id]), {'post': 'yes'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(pk=member_id).exists())
        self.assertEqual(AuditEvent.objects.filter(
            actor=self.technical, entity_id=str(member_id), action='configuration.permission.revoked',
            source='automatic', metadata__reason='account_deleted',
        ).count(), 2)

    def test_group_rename_delete_and_reverse_membership_changes_revoke(self):
        for action in ('remove', 'clear', 'rename', 'delete'):
            with self.subTest(action=action):
                role, _ = Group.objects.get_or_create(name=ROLE_STAFF_ADMIN)
                self.member.groups.add(role)
                self.assign(self.member)
                if action == 'remove':
                    role.user_set.remove(self.member)
                elif action == 'clear':
                    role.user_set.clear()
                elif action == 'rename':
                    role.name = 'Renamed role'
                    role.save()
                else:
                    role.delete()
                self.assertFalse(self.member.user_permissions.exists())
