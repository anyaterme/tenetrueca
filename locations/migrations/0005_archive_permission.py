from django.db import migrations


def grant(apps, schema_editor):
    alias = schema_editor.connection.alias
    ct, _ = apps.get_model('contenttypes', 'ContentType').objects.using(alias).get_or_create(
        app_label='locations', model='recyclingcenter')
    perm, _ = apps.get_model('auth', 'Permission').objects.using(alias).get_or_create(
        content_type=ct, codename='archive_recyclingcenter', defaults={'name': 'Puede archivar y trasladar puntos limpios'})
    admins = apps.get_model('accounts', 'User').objects.using(alias).filter(
        groups__name='Administración', is_staff=True, is_active=True, account_status='active').distinct()
    audit = apps.get_model('audit', 'AuditEvent')
    for user in admins:
        if audit.objects.using(alias).filter(action='center.archive_permission.initialized', entity='User',
                                            entity_id=str(user.pk)).exists():
            continue
        user.user_permissions.add(perm)
        audit.objects.using(alias).create(action='center.archive_permission.initialized', entity='User',
                                          entity_id=str(user.pk), source='migration')


def check_reverse(apps, schema_editor):
    if apps.get_model('locations', 'CenterArchive').objects.using(schema_editor.connection.alias).exists():
        raise RuntimeError('Hay traslados registrados. Conserva el esquema o recupera una copia completa y conciliada.')


class Migration(migrations.Migration):
    dependencies = [('locations', '0004_center_archive'), ('accounts', '0007_inclusive_labels'),
                    ('core', '0001_inclusive_role_names'), ('auth', '0012_alter_user_first_name_max_length')]
    operations = [migrations.RunPython(grant, check_reverse)]
