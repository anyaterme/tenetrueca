import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import UserCenterAccess
from assistant.models import PublicationEvaluation
from audit.models import AuditEvent
from catalog.models import Category, Destination, ReusableObject
from core.roles import ROLE_MODERATOR, ROLE_STAFF_ADMIN, ROLE_STAFF_MANAGER
from inventory.services import inspect_reception
from locations.models import RecyclingCenter
from moderation.services import moderate_publication
from publications.models import Publication, PublicationPhoto
from publications.tests.test_citizen_views import image_upload


class RaeTrackingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = RecyclingCenter.objects.create(name='Centro Norte', slug='norte')
        cls.b = RecyclingCenter.objects.create(name='Centro Sur', slug='sur')
        cls.transfer = Category.objects.create(name='Transferencia', slug='transferencia', destination='recycling')
        cls.exchange = Category.objects.create(name='Menaje', slug='menaje')
        user = get_user_model().objects.create_user
        cls.owner = user(username='owner', email='owner@example.test', habitual_recycling_center=cls.a)
        cls.operator = user(username='operator', email='operator@example.test')
        cls.supervisor = user(username='supervisor', email='supervisor@example.test')
        cls.manager = user(username='manager', email='manager@example.test')
        cls.admin = user(username='admin', email='admin@example.test')
        cls.manager.groups.add(Group.objects.get_or_create(name=ROLE_STAFF_MANAGER)[0])
        cls.admin.groups.add(Group.objects.get_or_create(name=ROLE_STAFF_ADMIN)[0])
        for staff, center, role in [(cls.operator, cls.a, 'operator'), (cls.supervisor, cls.a, 'supervisor'),
                                   (cls.supervisor, cls.b, 'supervisor'), (cls.manager, cls.b, 'supervisor')]:
            UserCenterAccess.objects.create(user=staff, center=center, role=role)
        cls.url = reverse('backoffice:rae_list')

    def setUp(self):
        self.client.force_login(self.operator)

    def publication(self, title='Radio', status='pending_review', **overrides):
        data = dict(submitter=self.owner, category=self.transfer, title=title, description='Artículo de prueba',
                    status=status, submitted_at=timezone.now(), approved_at=timezone.now() if status == 'approved' else None)
        return Publication.objects.create(**(data | overrides))

    def event(self, publication, action='publication.submitted', **overrides):
        return AuditEvent.objects.create(entity='Publication', entity_id=str(publication.pk), action=action, **overrides)

    def listing(self, user, **filters):
        self.client.force_login(user)
        response = self.client.get(self.url, filters)
        self.assertEqual(response.status_code, 200)
        return list(response.context['page_obj']), response.context['paginator'].count

    def inspect(self, publication, center, decision, **kwargs):
        return inspect_reception(publication_id=publication.pk, center=center, operator=self.supervisor,
                                 condition='good', decision=decision, notes='Comprobado en centro', **kwargs)

    def test_menu_states_unsent_and_empty_result(self):
        self.publication('Nunca enviado', 'withdrawn', submitted_at=None)
        self.publication('Borrador', 'draft', submitted_at=None)
        self.publication('Intercambio', category=self.exchange)
        self.assertEqual(self.listing(self.operator), ([], 0))
        for status in ['pending_review', 'changes_requested', 'approved', 'rejected', 'withdrawn']:
            self.publication(status, status)
        response = self.client.get(self.url)
        self.assertEqual(response.context['paginator'].count, 5)
        html = response.content.decode()
        self.assertLess(html.index('<span>Recepción</span>'), html.index('<span>RAEE</span>'))
        self.assertLess(html.index('<span>RAEE</span>'), html.index('<span>Recogidas QR</span>'))
        self.assertContains(response, f'href="{self.url}" class="is-active" aria-current="page"')
        self.assertContains(response, 'aria-label="RAEE"')
        self.assertEqual(self.listing(self.operator, review='rejected', reception='not_due')[1], 1)
        self.assertEqual(self.listing(self.operator, review='approved', reception='pending')[1], 1)
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_previous_links_redirect_to_raee_and_keep_filters(self):
        for suffix in ('?review=approved&page=2', '37/', '37/fotos/42/'):
            with self.subTest(suffix=suffix):
                self.assertRedirects(self.client.get('/backoffice/rae/' + suffix),
                                     '/backoffice/raee/' + suffix, fetch_redirect_response=False)
        self.assertEqual(self.url, '/backoffice/raee/')

    def test_history_dates_and_effective_state_after_retry(self):
        publication = self.publication(status='approved')
        start = timezone.now() - timedelta(days=12)
        previous = 0
        for days in [0, 1, 8]:
            _, attempt, _ = self.inspect(publication, self.a, 'rejected', previous_inspection=previous)
            previous = attempt.pk
            attempt.inspected_at = start + timedelta(days=days)
            attempt.save()
        self.assertEqual(self.listing(self.operator, reception='rejected'), ([publication], 1))
        item, _, _ = self.inspect(publication, self.b, 'accepted')
        dates = {'date_field': 'inspection', 'date_from': timezone.localdate(start),
                 'date_to': timezone.localdate(start + timedelta(days=1))}
        self.assertEqual(self.listing(self.supervisor, reception='accepted', **dates), ([publication], 1))
        self.assertEqual(self.listing(self.supervisor, reception='rejected', **dates)[1], 0)
        gap = timezone.localdate(start + timedelta(days=4))
        self.assertEqual(self.listing(self.supervisor, date_field='inspection', date_from=gap, date_to=gap)[1], 0)
        self.assertEqual(self.listing(self.operator)[1], 0)
        self.assertEqual(self.listing(self.manager, q=item.reference), ([publication], 1))
        response = self.client.get(reverse('backoffice:rae_detail', args=[publication.pk]))
        self.assertContains(response, 'Entrega rechazada', count=3)
        self.assertContains(response, 'Entrega aceptada', count=1)
        self.assertContains(response, 'Centro Norte')
        self.assertContains(response, 'Centro Sur')
        self.assertContains(response, 'Transferencia RAEE')
        self.assertNotContains(response, 'Registrar inspección')

    def test_current_centers_revoke_list_counts_files_and_operations(self):
        publication = self.publication(status='approved')
        with tempfile.TemporaryDirectory() as media, override_settings(PRIVATE_MEDIA_ROOT=media):
            photo = PublicationPhoto.objects.create(publication=publication, image=image_upload())
            urls = [reverse('backoffice:rae_detail', args=[publication.pk]),
                    reverse('backoffice:rae_photo', args=[publication.pk, photo.pk]),
                    reverse('publication_photo', args=[photo.pk]),
                    reverse('inventory:reception_detail', args=[publication.pk])]
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 200)
            self.assertIn('no-store', self.client.get(urls[1])['Cache-Control'])
            self.inspect(publication, self.a, 'rejected')
            self.owner.habitual_recycling_center = self.b
            self.owner.save(update_fields=['habitual_recycling_center'])
            self.operator.groups.add(Group.objects.get_or_create(name=ROLE_MODERATOR)[0])
            for url in urls + [reverse('moderation:detail', args=[publication.pk])]:
                self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(reverse('moderation:decide', args=[publication.pk]),
                                              {'decision': 'approve'}).status_code, 404)
            self.assertEqual(self.client.post(urls[-1], {'center': self.a.pk}).status_code, 404)
            self.assertNotContains(self.client.get(reverse('backoffice:dashboard')), publication.title)
            self.assertNotContains(self.client.get(reverse('inventory:reception_queue')), publication.title)
            self.assertEqual(self.listing(self.operator, center=self.b.pk, q=publication.title), ([], 0))
            self.assertEqual(self.listing(self.operator, q=publication.pk), ([], 0))
            self.assertEqual(self.listing(self.supervisor), ([publication], 1))
            UserCenterAccess.objects.filter(user=self.supervisor, center=self.b).update(is_active=False)
            self.assertEqual(self.client.get(urls[1]).status_code, 404)
            self.assertEqual(self.client.get(self.url).context['paginator'].count, 0)
            self.client.force_login(self.owner)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.get(urls[1]).status_code, 403)
            self.assertEqual(self.client.get(urls[2]).status_code, 200)
            self.client.logout()
            self.assertEqual(self.client.get(self.url).status_code, 302)
            self.assertEqual(self.client.get(urls[2]).status_code, 404)

    def test_reclassification_preserves_history_and_ordinary_workflow(self):
        publication = self.publication()
        original = self.event(publication, metadata={'center_id': self.a.pk, 'center_name': self.a.name,
                                                    'destination': 'recycling'})
        moderate_publication(publication_id=publication.pk, reviewer=self.admin, decision='request_changes',
                             notes='Revisar la categoría')
        publication.category = self.exchange
        publication.status = 'pending_review'
        publication.save()
        self.event(publication, before={'status': 'changes_requested', 'destination': 'recycling'},
                   metadata={'center_name': self.b.name, 'center_id': self.b.pk, 'destination': 'exchange'})
        self.owner.habitual_recycling_center = self.b
        self.owner.save(update_fields=['habitual_recycling_center'])
        self.assertEqual(self.listing(self.operator)[1], 0)
        self.assertEqual(self.listing(self.manager), ([publication], 1))
        response = self.client.get(reverse('backoffice:rae_detail', args=[publication.pk]))
        self.assertContains(response, 'Transferencia RAEE → Intercambio')
        self.assertContains(response, 'Cambios solicitados')
        self.assertContains(response, 'Centro Norte')
        original.refresh_from_db()
        self.assertEqual(original.metadata['center_id'], self.a.pk)
        moderate_publication(publication_id=publication.pk, reviewer=self.admin, decision='approve')
        item, _, _ = inspect_reception(publication_id=publication.pk, center=self.a, operator=self.operator,
                                       condition='good', decision='accepted')
        self.assertEqual(item.receipt_destination, Destination.EXCHANGE)
        self.assertTrue(ReusableObject.objects.public_catalog().filter(pk=item.pk).exists())
        self.assertEqual(self.listing(self.operator, q=item.reference), ([publication], 1))
        self.assertEqual(self.listing(self.manager)[1], 0)

    def test_unknown_legacy_history_without_inference_or_draft_suggestions(self):
        legacy = self.publication()
        event = self.event(legacy, after={'category_id': self.transfer.pk})
        ordinary = self.publication('Ordinario', category=self.exchange)
        unused = PublicationEvaluation.objects.create(publication=ordinary, origin='preanalysis', fingerprint='unused',
                                                     snapshot={'classification': {'destination': 'recycling'}})
        self.event(ordinary, metadata={'preanalysis_reused': False, 'preanalysis_id': unused.pk})
        historical = self.publication('Reclasificada', category=self.exchange)
        reused = PublicationEvaluation.objects.create(publication=historical, origin='preanalysis', fingerprint='used',
                                                     snapshot={'classification': {'destination': 'recycling'}})
        self.event(historical, metadata={'preanalysis_reused': True, 'preanalysis_id': reused.pk})
        self.assertCountEqual(self.listing(self.operator)[0], [legacy, historical])
        response = self.client.get(reverse('backoffice:rae_detail', args=[legacy.pk]))
        self.assertContains(response, 'Centro: Sin constancia')
        self.assertEqual(response.context['history'][0][2:], ('Sin constancia', 'Sin constancia'))
        event.refresh_from_db()
        self.assertEqual(event.metadata, {})

    def test_saving_transfer_edits_without_resubmitting_is_not_a_transfer_submission(self):
        publication = self.publication(status='changes_requested', category=self.exchange)
        self.event(publication, after={'category_id': self.exchange.pk}, metadata={'destination': 'exchange'})
        publication.category = self.transfer
        publication.save()
        exchange = {'status': 'changes_requested', 'category_id': self.exchange.pk, 'destination': 'exchange'}
        transfer = {'status': 'changes_requested', 'category_id': self.transfer.pk, 'destination': 'recycling'}
        self.event(publication, action='publication.updated', before=exchange, after=transfer)
        self.assertEqual(self.listing(self.operator)[1], 0)
        publication.category = self.exchange
        publication.save()
        self.event(publication, action='publication.updated', before=transfer, after=exchange)
        self.assertEqual(self.listing(self.operator)[1], 0)

    def test_pending_photo_and_operations_require_current_authority(self):
        publication = self.publication()
        with tempfile.TemporaryDirectory() as media, override_settings(PRIVATE_MEDIA_ROOT=media):
            photo = PublicationPhoto.objects.create(publication=publication, image=image_upload())
            url = reverse('backoffice:rae_photo', args=[publication.pk, photo.pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            response = self.client.get(reverse('backoffice:rae_detail', args=[publication.pk]))
            self.assertNotContains(response, 'Abrir Recepción')
            self.assertNotContains(response, 'Abrir Moderación')
            UserCenterAccess.objects.filter(user=self.operator).update(is_active=False)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.client.force_login(self.manager)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(reverse('moderation:reevaluate', args=[publication.pk])).status_code, 404)

    def test_historic_receiving_center_survives_later_inventory_and_profile_changes(self):
        publication = self.publication(status='approved')
        item, _, _ = self.inspect(publication, self.b, 'accepted')
        ReusableObject.objects.filter(pk=item.pk).update(center=self.a)
        self.assertEqual(self.listing(self.operator)[1], 0)
        self.assertEqual(self.listing(self.manager, center=self.b.pk), ([publication], 1))
        detail = self.client.get(reverse('backoffice:rae_detail', args=[publication.pk]))
        url = reverse('inventory:reception_detail', args=[publication.pk])
        self.assertContains(detail, f'href="{url}"')
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(url).status_code, 404)

    @override_settings(RECEPTION_PAGE_SIZE=1)
    def test_pagination_filters_admin_selection_and_photo_parent(self):
        first = self.publication('Radio uno')
        second = self.publication('Radio dos')
        response = self.client.get(self.url, {'q': 'Radio', 'review': 'pending_review'})
        self.assertContains(response, 'q=Radio&amp;review=pending_review&amp;page=2')
        self.assertEqual(self.listing(self.operator, q='Radio', page=2), ([first], 2))
        self.assertEqual(self.listing(self.operator, q=second.pk), ([second], 1))
        self.assertEqual(self.listing(self.operator, date_from='2026-05-02', date_to='2026-05-01')[1], 0)
        photo = PublicationPhoto.objects.create(publication=second, image='private/test.jpg')
        self.assertEqual(self.client.get(reverse('backoffice:rae_photo', args=[first.pk, photo.pk])).status_code, 404)
        self.assertEqual(self.listing(self.admin)[1], 2)
        session = self.client.session
        session['backoffice_admin_center_ids'] = [self.b.pk]
        session.save()
        self.assertEqual(self.client.get(self.url).context['paginator'].count, 0)
        self.assertEqual(self.client.get(reverse('backoffice:rae_detail', args=[first.pk])).status_code, 404)
        self.assertEqual(self.client.get(self.url, {'center': self.a.pk}).context['paginator'].count, 0)

    def test_unassigned_rae_is_visible_to_administration_only(self):
        self.owner.habitual_recycling_center = None
        self.owner.save(update_fields=['habitual_recycling_center'])
        publication = self.publication(status='approved')
        self.assertEqual(self.listing(self.admin), ([publication], 1))
        self.assertEqual(self.listing(self.supervisor), ([], 0))
        with self.assertRaises(PermissionDenied):
            self.inspect(publication, self.a, 'accepted')
