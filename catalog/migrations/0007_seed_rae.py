from django.db import migrations, models


def add_rae(apps, schema_editor):
    categories = apps.get_model('catalog', 'Category').objects.using(schema_editor.connection.alias)
    matches = categories.filter(models.Q(slug__iexact='rae') | models.Q(name__iexact='RAE'))
    if matches.exists():
        if matches.count() == 1 and matches.filter(slug='rae', destination='recycling', is_active=True).exists():
            return
        raise RuntimeError('Ya existe una categoría llamada RAE o con slug rae. Revisar antes de migrar.')
    categories.create(slug='rae', name='RAE', destination='recycling', is_active=True)


def remove_unused_rae(apps, schema_editor):
    alias = schema_editor.connection.alias
    categories = apps.get_model('catalog', 'Category').objects.using(alias)
    publications = apps.get_model('publications', 'Publication').objects.using(alias)
    items = apps.get_model('catalog', 'ReusableObject').objects.using(alias)
    recycling = categories.filter(destination='recycling')
    if (recycling.exclude(slug='rae').exists() or publications.filter(category__in=recycling).exists()
            or items.filter(models.Q(receipt_destination='recycling') | models.Q(status='transfer')
                            | models.Q(category_node__in=recycling)).exists()):
        raise RuntimeError('Hay categorías o historial de transferencia. Conservar la migración y sus datos.')
    recycling.filter(slug='rae').delete()


class Migration(migrations.Migration):
    dependencies = [('catalog', '0006_rae_destination')]
    operations = [migrations.RunPython(add_rae, remove_unused_rae)]
