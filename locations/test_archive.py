from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone, translation

from accounts.models import User, UserCenterAccess
from audit.models import AuditEvent
from catalog.models import Category, ReusableObject
from core.permissions import publication_operational_center
from inventory.services import finish_transfer, inspect_reception
from locations.archive import ImpactChanged, archive_center, destinations, impact
from locations.archive_mail import deliver_pending
from locations.models import ArchiveNotice, CenterArchive, RecyclingCenter, reference_center
from locations.services import public_centers
from operations.models import Operation
from points.models import PointMovement
from points.services import award_registration_points, points_balance
from publications.models import Publication
from reservations.models import Reservation
from reservations.services import cancel_reservation, complete_pickup, create_reservation


class ArchiveFixtures:
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = [RecyclingCenter.objects.create(name='Centro '+s, slug='centro-'+s.lower(),
            address='Calle '+s, schedule='9–17', show_on_public_map=True, latitude=28, longitude=-16) for s in 'ABC']
        self.admin = User.objects.create_superuser(email='admin@example.test', first_name='Andrea')
        self.admin.groups.add(Group.objects.get_or_create(name='Administración')[0])
        self.grant = Permission.objects.get(codename='archive_recyclingcenter')
        self.admin.user_permissions.add(self.grant)
        self.owner = self.citizen('owner', self.a)
        self.buyer = self.citizen('buyer', self.b)
        self.cat = Category.objects.create(name='Juegos', slug='test-juegos')
        self.raee = Category.objects.create(name='Prueba RAEE', slug='test-raee', destination='recycling')

    def citizen(self, name, center, status='active'):
        return User.objects.create_user(email=f'{name}@example.test', first_name=name,
                                        habitual_recycling_center=center, account_status=status)

    def publication(self, *, category=None, owner=None, status='approved'):
        return Publication.objects.create(submitter=owner or self.owner, category=category or self.cat,
            title='Artículo de prueba', description='Descripción', submitted_at=timezone.now(), status=status,
            approved_at=timezone.now() if status == 'approved' else None)

    def receive(self, pub, center=None):
        return inspect_reception(publication_id=pub.pk, operator=self.admin, center=center or self.a,
                                 decision='accepted', condition='good', internal_location='Estante 5')[0]

    def payload(self, a=None, b=None, **options):
        a, b = a or self.a, b or self.b
        return dict(actor=self.admin, origin_id=a.pk, destination_id=b.pk,
                    signature=impact(a,b,timezone.now())['signature'], move_staff=False, reason='Cierre de prueba',
                    coordinated=True, confirmed=True) | options


class ArchiveTests(ArchiveFixtures, TestCase):
    def test_empty_history_and_protected_center(self):
        self.owner.habitual_recycling_center = self.c
        self.owner.save()
        args = self.payload()
        result = archive_center(**args)
        self.assertEqual(archive_center(**args), result)
        self.assertFalse(public_centers().filter(pk=self.a.pk).exists())
        self.assertFalse(result.report['moved'])
        self.a.refresh_from_db()
        self.a.is_active = True
        with self.assertRaises(ValidationError):
            self.a.save()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse('locations:edit', args=[self.a.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('admin:locations_recyclingcenter_delete', args=[self.a.pk])).status_code, 403)
        for url in ['locations:history','locations:archive_detail','locations:archive_report']:
            resp = self.client.get(reverse(url,args=[] if url.endswith('history') else [self.a.pk]))
            self.assertContains(resp, self.a.name)

    def test_pickup_history_points_same_qr_and_explicit_staff_transfer(self):
        pub = self.publication()
        item = self.receive(pub)
        award_registration_points(user=self.buyer)
        reservation = create_reservation(inventory_item_id=item.pk, user=self.buyer)
        token = reservation.qr_token()
        operator = self.citizen('operator', self.c)
        source = UserCenterAccess.objects.create(user=operator, role='operator', center=self.a)
        existing = UserCenterAccess.objects.create(user=operator, role='operator', center=self.b)
        balance, movements = points_balance(self.buyer), PointMovement.objects.count()
        result = archive_center(**self.payload(move_staff=True))
        source.refresh_from_db()
        self.assertFalse(source.is_active)
        self.assertEqual(result.report['assignments'][0]['destination'], existing.pk)
        self.assertEqual(UserCenterAccess.objects.filter(user=operator,is_active=True).count(), 1)
        self.assertEqual(PointMovement.objects.count(), movements)
        current = Reservation.objects.get(pk=reservation.pk)
        self.assertEqual((current.qr_identifier, current.public_id, current.reserved_at),
                         (reservation.qr_identifier, reservation.public_id, reservation.reserved_at))
        self.assertEqual(current.expires_at, result.occurred_at + timedelta(days=7))
        item.refresh_from_db()
        self.assertEqual((item.status,item.center_id,item.internal_location),('reserved',self.b.pk,''))
        self.assertEqual(pub.reception_inspections.get().center_id,self.a.pk)
        self.assertEqual(Operation.objects.get(operation_type='deposit').center_id,self.a.pk)
        self.assertTrue(complete_pickup(token=token, operator=operator)[1])
        self.assertEqual(points_balance(self.buyer),balance-50)
        self.assertEqual(points_balance(self.owner),100)

    def test_suspended_pending_raee_and_successive_closures(self):
        inactive = self.citizen('suspended',self.a,'suspended')
        pending = self.publication(category=self.raee, owner=inactive)
        review = self.publication(owner=inactive, status='pending_review')
        closed = self.publication(category=self.raee, status='rejected')
        received = self.receive(self.publication(category=self.raee))
        completed = self.receive(self.publication(category=self.raee))
        finish_transfer(operator=self.admin, publication_id=completed.publication_id)
        first = archive_center(**self.payload())
        second = archive_center(**self.payload(self.b,self.c))
        inactive.refresh_from_db()
        self.assertEqual(inactive.habitual_recycling_center_id,self.a.pk)
        self.a.refresh_from_db()
        self.assertEqual(reference_center(self.a),self.c)
        inactive.account_status='active'
        inactive.save(update_fields=['account_status'])
        inactive.refresh_from_db()
        self.assertEqual(inactive.habitual_recycling_center,self.c)
        self.assertEqual(Publication.objects.filter(pk__in=[pending.pk, review.pk]).exclude(routed_center=self.c).count(),0)
        received.refresh_from_db()
        completed.refresh_from_db()
        self.assertEqual((received.center_id,completed.center_id,completed.status),(self.c.pk,self.a.pk,'transferred'))
        self.assertEqual(received.reception_inspections.get().center_id,self.a.pk)
        closed.refresh_from_db()
        self.assertEqual(closed.routed_center, self.a)
        self.assertIn(closed.pk, first.report['retained_publications'])
        self.assertEqual(first.report['groups']['pending_raee'],[pending.pk])
        self.assertIn(completed.pk,first.report['groups']['retained'])
        self.assertEqual(second.report['groups']['received_raee'],[received.pk])
        self.assertFalse(ReusableObject.objects.public_catalog().filter(pk=received.pk).exists())
        self.assertEqual(self.receive(pending,self.c).center_id,self.c.pk)

    def test_expired_and_cancelled_history(self):
        award_registration_points(user=self.buyer)
        one, two = [self.receive(self.publication()) for _ in range(2)]
        cancelled = create_reservation(inventory_item_id=one.pk,user=self.buyer)
        cancel_reservation(reservation_public_id=cancelled.public_id,user=self.buyer)
        expired = create_reservation(inventory_item_id=two.pk,user=self.buyer)
        yesterday = timezone.now()-timedelta(days=1)
        Reservation.objects.filter(pk=expired.pk).update(expires_at=yesterday,reserved_at=yesterday-timedelta(days=7))
        result = archive_center(**self.payload())
        self.assertEqual(result.report['groups']['expired'],[expired.pk])
        for row, status in [(expired,'expired'),(cancelled,'cancelled')]:
            row.refresh_from_db()
            self.assertEqual((row.status,row.display_center),(status,self.a))
            self.assertIsNotNone(row.qr_invalidated_at)
        self.assertEqual(expired.expires_at,yesterday)
        two.refresh_from_db()
        self.assertEqual(two.status,'available')

    def test_conflicts_and_default_deactivation(self):
        manager = self.citizen('manager',self.c)
        manager.groups.add(Group.objects.get_or_create(name='Gestión')[0])
        assignment = UserCenterAccess.objects.create(user=manager,center=self.a,role='supervisor')
        UserCenterAccess.objects.bulk_create([UserCenterAccess(user=manager,center=self.c,role='operator')])
        self.assertEqual(impact(self.a,self.b,timezone.now())['conflicts'],[manager.pk])
        with self.assertRaises(ValidationError):
            archive_center(**self.payload(move_staff=True))
        archive_center(**self.payload())
        manager.refresh_from_db()
        assignment.refresh_from_db()
        self.assertTrue(manager.is_active)
        self.assertFalse(assignment.is_active)
        self.assertFalse(UserCenterAccess.objects.filter(user=manager,center=self.b).exists())

    def test_changed_identity_and_atomic_rollback(self):
        args = self.payload()
        self.owner.habitual_recycling_center=self.c
        self.owner.save()
        self.citizen('replacement',self.a)
        with self.assertRaises(ImpactChanged):
            archive_center(**args)
        item = self.receive(self.publication())
        with patch.object(ArchiveNotice.objects,'bulk_create', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            archive_center(**self.payload())
        self.assertFalse(CenterArchive.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action='center.archived').exists())
        item.refresh_from_db()
        self.assertEqual(item.center,self.a)

    def test_wizard_replay_stale_keys_permissions_destinations(self):
        url = reverse('locations:wizard', args=[self.a.pk])
        for user in [self.buyer, self.admin]:
            self.client.force_login(user)
            if user == self.admin:
                self.admin.user_permissions.remove(self.grant)
            self.assertEqual(self.client.get(url).status_code,403)
            self.assertEqual(self.client.post(url, {'stage':'commit'}).status_code,403)
        self.admin.user_permissions.add(self.grant)
        self.assertContains(self.client.get(url), 'Revisar impacto')
        token = self.client.post(url,dict(stage='preview',destination=self.b.pk)).context['token']
        self.assertEqual(self.client.post(reverse('locations:wizard',args=[self.c.pk]),dict(stage='policy',token=token)).status_code,403)
        checked = self.client.post(url,dict(stage='policy',token=token,policy='deactivate'))
        confirmed = dict(stage='commit',token=checked.context['token'],reason='Prueba',coordinated='on',confirmed='on')
        self.assertContains(self.client.post(url,confirmed|{'reason':''}), 'error')
        self.publication(status='pending_review')
        self.assertEqual(self.client.post(url,confirmed).context['step'],2)
        token = self.client.post(url,dict(stage='preview',destination=self.b.pk)).context['token']
        confirmed['token']=self.client.post(url,dict(stage='policy',token=token,policy='deactivate')).context['token']
        for _ in range(2):
            self.assertRedirects(self.client.post(url,confirmed),reverse('locations:archive_detail',args=[self.a.pk]))
        self.assertEqual(CenterArchive.objects.count(),1)
        self.b.operational_status='temporarily_closed'
        self.b.save()
        self.assertFalse(destinations(self.c.pk).exists())
        self.assertContains(self.client.get(reverse('locations:wizard',args=[self.c.pk])),'No hay otro punto')
        for destination in [self.a,self.b,self.c]:
            with self.assertRaises(ValidationError):
                impact(self.c,destination,timezone.now())

    def test_data_migrations_use_only_evidence_and_respect_individual_revocation(self):
        from importlib import import_module
        from types import SimpleNamespace
        from django.apps import apps
        from django.db import connection
        schema = SimpleNamespace(connection=connection)
        migration = import_module('locations.migrations.0005_archive_permission')
        self.admin.user_permissions.remove(self.grant)
        migration.grant(apps, schema)
        self.assertTrue(self.admin.user_permissions.filter(pk=self.grant.pk).exists())
        self.admin.user_permissions.remove(self.grant)
        migration.grant(apps, schema)
        self.assertFalse(self.admin.user_permissions.filter(pk=self.grant.pk).exists())
        self.assertEqual(AuditEvent.objects.filter(action='center.archive_permission.initialized',
                                                  entity_id=str(self.admin.pk)).count(), 1)
        award_registration_points(user=self.buyer)
        item = self.receive(self.publication())
        res = create_reservation(inventory_item_id=item.pk, user=self.buyer)
        cancel_reservation(reservation_public_id=res.public_id, user=self.buyer)
        Reservation.objects.filter(pk=res.pk).update(closed_center=None)
        ReusableObject.objects.filter(pk=item.pk).update(center=self.c)
        backfill = import_module('reservations.migrations.0003_center_archive').restore_evidenced_centers
        backfill(apps, schema)
        res.refresh_from_db()
        self.assertEqual(res.closed_center, self.a)
        Reservation.objects.filter(pk=res.pk).update(closed_center=None)
        Operation.objects.filter(status='cancelled', reusable_object=item).update(center=self.b)
        backfill(apps, schema)
        res.refresh_from_db()
        self.assertIsNone(res.display_center)

    def test_archived_backend_guards_and_chatbot_directory(self):
        from chatbot.knowledge.normalization import KnowledgeQuery
        from chatbot.knowledge.sources import centers
        archive_center(**self.payload())
        self.assertFalse(centers.retrieve(KnowledgeQuery((), 'es'), timezone.now(), ids=[self.a.pk]))
        with self.assertRaises(ValidationError):
            UserCenterAccess.objects.create(center=self.a, role='operator', user=self.buyer)
        with self.assertRaises(ValidationError):
            self.citizen('new', self.a)
        with self.assertRaises(PermissionDenied):
            self.receive(self.publication(), self.a)
        self.client.force_login(self.admin)
        self.admin.groups.clear()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('locations:wizard', args=[self.b.pk])).status_code, 403)
        self.buyer.groups.add(Group.objects.get_or_create(name='Gestión')[0])
        self.buyer.is_staff = True
        self.buyer.save(update_fields=['is_staff'])
        UserCenterAccess.objects.create(user=self.buyer, center=self.b, role='supervisor')
        self.buyer.user_permissions.add(self.grant)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse('locations:wizard', args=[self.b.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('locations:archive_report', args=[self.a.pk])).status_code, 403)

    def test_history_filters_and_evidence_for_legacy_reservation(self):
        result = archive_center(**self.payload())
        self.client.force_login(self.admin)
        url = reverse('locations:history')
        self.assertContains(self.client.get(url, {'destination': self.b.pk}), self.a.name)
        self.assertEqual(self.client.get(url, {'destination': self.c.pk}).context['paginator'].count, 0)
        self.assertEqual(self.client.get(url, {'q': 'Centro A'}).context['paginator'].count, 1)
        future = (result.occurred_at + timedelta(days=2)).date().isoformat()
        self.assertEqual(self.client.get(url, {'since': future}).context['paginator'].count, 0)
        for tab in ['moved', 'retained', 'inspections', 'pickups', 'reservations', 'raee', 'transfers', 'users', 'staff']:
            resp = self.client.get(reverse('locations:archive_detail',args=[self.a.pk]), {'section':tab, 'page':2})
            self.assertEqual(resp.status_code,200)

    def test_consolidated_mail_failures_and_retry(self):
        self.owner.preferences={'language':'en'}
        self.owner.save()
        self.publication()
        with patch('locations.archive_mail.EmailMultiAlternatives.send',side_effect=OSError), self.captureOnCommitCallbacks(execute=True):
            result = archive_center(**self.payload())
        notice = ArchiveNotice.objects.get()
        self.assertEqual((notice.user,notice.attempts,notice.error),(self.owner,1,'OSError'))
        self.assertTrue(notice.details['habitual'])
        deliver_pending(result.pk)
        deliver_pending(result.pk)
        notice.refresh_from_db()
        self.assertEqual((len(mail.outbox),notice.attempts,notice.error),(1,2,''))
        self.assertIn('Centro B',mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].subject,'Your TRUEC@ recycling center has changed')


@skipUnlessDBFeature('has_select_for_update')
class ArchiveConcurrencyTests(ArchiveFixtures, TransactionTestCase):
    def race(self, a, b):
        barrier=Barrier(2)
        def run(fn):
            try:
                barrier.wait(timeout=8)
                return fn()
            except (ValidationError, PermissionDenied) as error:
                return error
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[pool.submit(run,fn) for fn in [a,b]]
            return [r.result(timeout=20) for r in results]

    def test_concurrent_same_archive(self):
        args=self.payload()
        one,two=self.race(lambda:archive_center(**args),lambda:archive_center(**args))
        self.assertEqual(one.pk,two.pk)
        self.assertEqual(CenterArchive.objects.count(),1)

    def test_concurrent_reception(self):
        pub=self.publication()
        args=self.payload()
        result,item=self.race(lambda:archive_center(**args),lambda:self.receive(pub))
        if isinstance(result,ImpactChanged):
            self.assertEqual(item.center,self.a)
            archive_center(**self.payload())
        else:
            self.assertIsInstance(item,PermissionDenied)
            self.receive(pub,self.b)
        self.assertEqual(pub.reception_inspections.count(),1)
        self.assertEqual(pub.inventory_object.center,self.b)

    def test_concurrent_pickup(self):
        item=self.receive(self.publication())
        award_registration_points(user=self.buyer)
        reservation=create_reservation(user=self.buyer,inventory_item_id=item.pk)
        args=self.payload()
        result,pickup=self.race(lambda:archive_center(**args),lambda:complete_pickup(token=reservation.qr_token(),operator=self.admin))
        self.assertTrue(pickup[1])
        if isinstance(result,ImpactChanged):
            archive_center(**self.payload())
            expected=self.a
        else:
            expected=self.b
        reservation.refresh_from_db()
        self.assertEqual(reservation.pickup_center,expected)
        self.assertEqual(reservation.inventory_item.center,expected)

    def test_concurrent_habitual_change(self):
        args=self.payload()
        def change():
            self.owner.habitual_recycling_center=self.c
            self.owner.save(update_fields=['habitual_recycling_center'])
        result,_=self.race(lambda:archive_center(**args),change)
        if isinstance(result,ImpactChanged):
            archive_center(**self.payload())
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.habitual_recycling_center,self.c)

    def test_concurrent_new_reservation(self):
        item = self.receive(self.publication())
        award_registration_points(user=self.buyer)
        args = self.payload()
        result, reservation = self.race(lambda: archive_center(**args),
            lambda: create_reservation(inventory_item_id=item.pk, user=self.buyer))
        self.assertIsInstance(reservation, Reservation)
        if isinstance(result, ImpactChanged):
            result = archive_center(**self.payload())
            self.assertIn(reservation.pk, result.report['groups']['reservations'])
        else:
            self.assertNotIn(reservation.pk, result.report['groups']['reservations'])
        reservation.refresh_from_db()
        self.assertEqual(reservation.inventory_item.center, self.b)

    def test_opposite_archives_cannot_create_a_cycle(self):
        first, second = self.payload(), self.payload(self.b,self.a)
        outcomes = self.race(lambda: archive_center(**first), lambda: archive_center(**second))
        self.assertEqual(sum(isinstance(value, CenterArchive) for value in outcomes),1)
        archive = CenterArchive.objects.get()
        self.assertEqual(reference_center(archive.origin),archive.destination)
