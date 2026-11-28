from unittest import skipIf

from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


@skipIf(settings.MIGRATION_MODULES.get('catalog', 'enabled') is None, 'Requiere migraciones reales')
class RaeMigrationTests(TransactionTestCase):
    def test_history_defaults_seed_collision_and_protected_reverse(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        before = [target for target in latest if target[0] != 'catalog'] + [('catalog', '0005_favorite')]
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
            MigrationExecutor(connection).migrate(latest)
            from catalog.models import Category
            from publications.models import Publication
            self.assertEqual(Category.objects.get(pk=ordinary.pk).destination, 'exchange')
            self.assertEqual(Publication.objects.get(pk=publication.pk).category_id, ordinary.pk)
            rae = Category.objects.get(slug='rae', is_active=True, destination='recycling')
            used = Publication.objects.create(title='Radio', description='Prueba', submitter_id=user.pk, category=rae)
            with self.assertRaisesMessage(RuntimeError, 'Conservar la migración'):
                MigrationExecutor(connection).migrate(before)
            self.assertTrue(Publication.objects.filter(pk=used.pk).exists())
            used.delete()
            MigrationExecutor(connection).migrate(before)
            self.assertFalse(old_categories.filter(slug='rae').exists())
        finally:
            MigrationExecutor(connection).migrate(latest)
