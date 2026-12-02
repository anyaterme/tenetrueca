from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from accounts.models import UserCenterAccess
from audit.models import AuditEvent
from catalog.models import Category, Destination, Favorite
from inventory.models import InventoryItem, ReceptionInspection
from inventory.services import inspect_reception
from locations.models import RecyclingCenter
from moderation.services import moderate_publication
from operations.models import Operation
from points.services import points_balance
from publications.models import Publication, PublicationPhoto
from reservations.models import Reservation
from reservations.services import create_reservation


class RaeDeliveryFixture:
    def setUp(self):
        super().setUp()
        users = get_user_model().objects
        self.owner = users.create_user(username='owner', email='owner@example.test')
        self.operator = users.create_user(username='operator', email='operator@example.test')
        self.visitor = users.create_user(username='visitor', email='visitor@example.test')
        self.center = RecyclingCenter.objects.create(name='Punto Limpio', slug='centro-rae')
        self.owner.habitual_recycling_center = self.center
        self.owner.save(update_fields=['habitual_recycling_center'])
        UserCenterAccess.objects.create(user=self.operator, center=self.center, role=UserCenterAccess.ScopeRole.OPERATOR)
        self.category = Category.objects.create(name='Electrónica en prueba', slug='transfer-test', destination=Destination.RECYCLING)
        self.publication = Publication.objects.create(submitter=self.owner, title='Radio portátil',
            description='Radio para entregar', category=self.category, status='approved', approved_at=timezone.now())

    def inspect(self, **changes):
        data = dict(publication_id=self.publication.pk, operator=self.operator, center=self.center,
                    condition=InventoryItem.Condition.GOOD, decision=ReceptionInspection.Decision.ACCEPT)
        return inspect_reception(**dict(data, **changes))


class RaeDeliveryTests(RaeDeliveryFixture, TestCase):
    def test_accepted_points_private_history_and_guards_even_if_status_is_overwritten(self):
        url = reverse('inventory:reception_detail', args=[self.publication.pk])
        self.client.force_login(self.operator)
        self.assertContains(self.client.get(url), 'Depositar en el contenedor de RAEE')
        payload = dict(center=self.center.pk, condition='good', decision='accepted', previous_inspection=0)
        self.client.post(url, payload)
        receipt = self.client.post(url, payload, follow=True)
        self.assertContains(receipt, 'Recibido para transferencia')
        self.assertNotContains(receipt, 'Ver en el catálogo')
        item = InventoryItem.objects.get(publication=self.publication)
        self.assertEqual((item.status, item.receipt_destination), ('transfer', 'recycling'))
        self.assertEqual(Operation.objects.get(reusable_object=item).metadata['destination'], 'recycling')
        self.assertEqual(self.owner.point_movements.count(), 1)
        self.assertEqual(points_balance(self.owner), 100)
        self.assertEqual(self.publication.reception_inspections.count(), 1)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse('publications:list')), 'Transferencia')
        self.assertContains(self.client.get(reverse('publications:detail', args=[self.publication.pk])), 'Ya se han abonado')
        item.status = 'available'
        with self.assertRaises(ValidationError):
            item.save()
        InventoryItem.objects.filter(pk=item.pk).update(status='available')
        self.assertFalse(InventoryItem.objects.available().filter(pk=item.pk).exists())
        self.client.force_login(self.visitor)
        for filters in ({}, {'q': 'Radio'}, {'category': self.category.slug}):
            response = self.client.get(reverse('catalog:list'), filters)
            self.assertNotContains(response, item.title)
            self.assertNotContains(response, self.category.name)
        self.assertNotContains(self.client.get('/'), item.title)
        for action, method in [('catalog:detail', self.client.get), ('reservations:create', self.client.post),
                               ('catalog:favorite_add', self.client.post), ('catalog:favorite_remove', self.client.post)]:
            response = method(reverse(action, args=[item.reference]))
            self.assertEqual(response.status_code, 404)
            self.assertNotContains(response, item.title, status_code=404)
        Favorite.objects.create(user=self.visitor, reusable_object=item)
        self.assertNotContains(self.client.get(reverse('catalog:favorites')), item.title)
        photo = PublicationPhoto.objects.create(publication=self.publication, image='private/rae.jpg')
        self.assertFalse(photo.is_publicly_accessible)
        self.assertEqual(self.client.get(reverse('publication_photo', args=[photo.pk])).status_code, 404)
        with self.assertRaises(ValidationError):
            create_reservation(inventory_item_id=item.pk, user=self.visitor)
        self.assertFalse(Reservation.objects.exists())
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_delivery_rule_applies_to_both_destinations_and_replays(self):
        from configuration.point_rules import DELIVERY, change_amount, current_version
        from configuration.tests.test_point_rules import editor
        actor = editor()
        old = current_version(DELIVERY)
        self.inspect()
        new = change_amount(DELIVERY, expected_version=old.version, value=135,
                            reason='Cambio de entrega', actor=actor)
        self.inspect()
        self.assertEqual(list(self.owner.point_movements.values_list('amount', 'rule_version_id')), [(100, old.pk)])
        regular = Category.objects.create(name='Otra categoría', slug='otra-categoria')
        self.publication = Publication.objects.create(submitter=self.owner, title='Mesa de madera',
            description='Una mesa', category=regular, status='approved', approved_at=timezone.now())
        self.inspect(internal_location='A1')
        self.assertEqual(self.owner.point_movements.get(rule_version=new).amount, 135)
        self.assertEqual(points_balance(self.owner), 235)

    def test_rejection_replay_and_later_delivery(self):
        kwargs = dict(decision='rejected', notes='Entrega rechazada tras la inspección.', previous_inspection=0)
        self.assertTrue(self.inspect(**kwargs)[2])
        self.assertFalse(self.inspect(**kwargs)[2])
        self.assertEqual(self.publication.reception_inspections.count(), 1)
        self.assertEqual(points_balance(self.owner), 0)
        self.assertFalse(InventoryItem.objects.exists())
        self.client.force_login(self.owner)
        response = self.client.get(reverse('publications:detail', args=[self.publication.pk]))
        self.assertContains(response, 'No se han abonado puntos.')
        self.assertNotContains(response, 'Puedes entregar el RAEE')
        event = AuditEvent.objects.get(action='inventory.reception.rejected')
        self.assertEqual(event.metadata['destination'], 'recycling')
        self.inspect(previous_inspection=self.publication.reception_inspections.get().pk)
        self.assertEqual(points_balance(self.owner), 100)

    def test_failed_award_rolls_back_entire_acceptance(self):
        with patch('inventory.services.award_accepted_object_points', side_effect=RuntimeError('test')):
            with self.assertRaises(RuntimeError):
                self.inspect()
        self.assertFalse(InventoryItem.objects.exists())
        self.assertFalse(ReceptionInspection.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action='inventory.reception.accepted').exists())
        self.assertEqual(points_balance(self.owner), 0)
        self.assertTrue(self.inspect()[2])

    def test_category_changes_and_moderation(self):
        regular = Category.objects.create(name='Juego', slug='juego')
        reviewer = get_user_model().objects.create_superuser(username='reviewer', email='reviewer@example.test')
        for decision, final_status in [('request_changes', 'changes_requested'), ('reject', 'rejected'), ('approve', 'approved')]:
            proposal = Publication.objects.create(submitter=self.owner, category=regular, title='Propuesta',
                                                  description='Descripción', status='pending_review', submitted_at=timezone.now())
            proposal.category = self.category
            proposal.save()
            self.client.force_login(reviewer)
            self.assertContains(self.client.get(reverse('moderation:detail', args=[proposal.pk])), 'Transferencia RAEE')
            moderate_publication(publication_id=proposal.pk, reviewer=reviewer, decision=decision, notes='Revisión manual')
            proposal.refresh_from_db()
            self.assertEqual(proposal.status, final_status)
            self.assertEqual(points_balance(self.owner), 0)
            self.assertFalse(InventoryItem.objects.exists())
        proposal.category = regular
        with self.assertRaises(ValidationError):
            proposal.save()
        item, _, _ = self.inspect()
        self.publication.category = regular
        with self.assertRaises(ValidationError):
            self.publication.save()
        self.category.destination = Destination.EXCHANGE
        with self.assertRaises(ValidationError):
            self.category.save()
        item.category_node = regular
        with self.assertRaises(ValidationError):
            item.save()
        item.refresh_from_db()
        item.receipt_destination = Destination.EXCHANGE
        with self.assertRaises(ValidationError):
            item.save()
        self.assertEqual(points_balance(self.owner), 100)


class RaeConcurrentDeliveryTests(RaeDeliveryFixture, TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_simultaneous_acceptances_commit_once(self):
        ready = Barrier(2)
        def receive():
            try:
                ready.wait(timeout=10)
                return self.inspect()[2]
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [workers.submit(receive) for _ in range(2)]
            self.assertCountEqual([result.result(timeout=15) for result in results], [True, False])
        self.assertEqual(self.publication.reception_inspections.count(), 1)
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(self.owner.point_movements.count(), 1)
        self.assertEqual(points_balance(self.owner), 100)
