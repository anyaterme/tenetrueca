from django.db import migrations, models


def rename_category(apps, schema_editor, old_name, new_name):
    alias = schema_editor.connection.alias
    categories = apps.get_model('catalog', 'Category').objects.using(alias)
    items = apps.get_model('catalog', 'ReusableObject').objects.using(alias)
    category = categories.filter(slug=old_name.lower(), destination='recycling').first()
    if category is None:
        return

    conflict = models.Q(slug__iexact=new_name.lower()) | models.Q(name__iexact=new_name)
    if categories.exclude(pk=category.pk).filter(conflict).exists():
        raise RuntimeError(f'Ya existe otra categoría con la denominación {new_name}. Revisa la coincidencia.')

    changes = {'slug': new_name.lower()}
    if category.name.casefold() == old_name.casefold():
        changes['name'] = new_name
    categories.filter(pk=category.pk).update(**changes)
    items.filter(category_node_id=category.pk, receipt_destination='recycling',
                 category__iexact=old_name).update(category=new_name)


def forwards(apps, schema_editor):
    rename_category(apps, schema_editor, 'RAE', 'RAEE')


def backwards(apps, schema_editor):
    rename_category(apps, schema_editor, 'RAEE', 'RAE')


class Migration(migrations.Migration):
    dependencies = [('catalog', '0007_seed_rae')]
    operations = [
        migrations.AlterField(
            model_name='category', name='destination',
            field=models.CharField(choices=[('exchange', 'Intercambio'), ('recycling', 'Transferencia RAEE')],
                                   default='exchange', max_length=12),
        ),
        migrations.AlterField(
            model_name='reusableobject', name='receipt_destination',
            field=models.CharField(choices=[('exchange', 'Intercambio'), ('recycling', 'Transferencia RAEE')],
                                   default='exchange', editable=False, max_length=12),
        ),
        migrations.RunPython(forwards, backwards),
    ]
