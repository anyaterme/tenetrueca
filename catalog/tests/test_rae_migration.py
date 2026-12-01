from unittest import skipIf

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


@skipIf(settings.MIGRATION_MODULES.get('catalog', 'enabled') is None, 'Requiere migraciones reales')
class RaeMigrationTests(TransactionTestCase):
    def test_history_defaults_seed_collision_and_protected_reverse(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        before = [target for target in latest if target[0] != 'catalog'] + [('catalog', '0005_favorite')]
        seeded = [target for target in latest if target[0] != 'catalog'] + [('catalog', '0007_seed_rae')]
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        old_categories = old.get_model('catalog', 'Category').objects
        ordinary = old_categories.create(name='Juegos', slug='old-games')
        user = old.get_model('accounts', 'User').objects.create(username='previous-owner', email='previous@example.test')
        publication = old.get_model('publications', 'Publication').objects.create(
            title='Juego', description='Anterior', submitter_id=user.pk, category_id=ordinary.pk)
        try:
            conflict = old_categories.create(name='RAE', slug='otra-clasificacion')
            with self.assertRaisesMessage(RuntimeError, 'Ya existe una categoría'):
                MigrationExecutor(connection).migrate(latest)
            conflict.delete()
            MigrationExecutor(connection).migrate(seeded)
            seeded_apps = executor.loader.project_state(seeded).apps
            category = seeded_apps.get_model('catalog', 'Category').objects.get(slug='rae')
            used = seeded_apps.get_model('publications', 'Publication').objects.create(
                title='Radio', description='Prueba', status='approved', submitter_id=user.pk, category_id=category.pk)
            center = old.get_model('locations', 'RecyclingCenter').objects.create(name='Centro', slug='centro')
            item = seeded_apps.get_model('catalog', 'ReusableObject').objects.create(
                reference='REC-1', owner_id=user.pk, center_id=center.pk, publication_id=used.pk,
                title='Radio', category_node_id=category.pk, category='RAE', receipt_destination='recycling',
                status='transfer', condition='good', validated_at=timezone.now(), validated_by_id=user.pk)
            conflict = seeded_apps.get_model('catalog', 'Category').objects.create(name='RAEE', slug='otro-destino')
            with self.assertRaisesMessage(RuntimeError, 'Ya existe otra categoría'):
                MigrationExecutor(connection).migrate(latest)
            conflict.delete()
            MigrationExecutor(connection).migrate(latest)
            from catalog.models import Category
            from publications.models import Publication
            self.assertEqual(Category.objects.get(pk=ordinary.pk).destination, 'exchange')
            self.assertEqual(Publication.objects.get(pk=publication.pk).category_id, ordinary.pk)
            raee = Category.objects.get(slug='raee', is_active=True, destination='recycling')
            self.assertEqual((raee.pk, raee.name), (category.pk, 'RAEE'))
            self.assertEqual(Publication.objects.get(pk=used.pk).category_id, raee.pk)
            item.refresh_from_db()
            self.assertEqual((item.category_node_id, item.category, item.receipt_destination),
                             (raee.pk, 'RAEE', 'recycling'))
            with self.assertRaisesMessage(RuntimeError, 'Conservar la migración'):
                MigrationExecutor(connection).migrate(before)
            self.assertTrue(Publication.objects.filter(pk=used.pk).exists())
            item.refresh_from_db()
            self.assertEqual(item.category, 'RAE')
            item.delete()
            used.delete()
            MigrationExecutor(connection).migrate(before)
            self.assertFalse(old_categories.filter(slug='rae').exists())
        finally:
            MigrationExecutor(connection).migrate(latest)
