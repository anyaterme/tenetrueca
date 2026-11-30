from django.db import migrations


PERMISSIONS = (
    ('access_configuration', 'Puede acceder a Configuración'),
    ('manage_email_configuration', 'Puede gestionar la configuración de correo'),
)


def individual_access(apps, schema_editor):
    db = schema_editor.connection.alias
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    Group = apps.get_model('auth', 'Group')
    User = apps.get_model('accounts', 'User')
    AuditEvent = apps.get_model('audit', 'AuditEvent')
    content_type, _ = ContentType.objects.using(db).get_or_create(
        app_label='configuration', model='emailconfiguration',
    )
    for code, name in PERMISSIONS:
        permission, _ = Permission.objects.using(db).get_or_create(
            content_type=content_type, codename=code, defaults={'name': name},
        )
        Group.permissions.through.objects.using(db).filter(permission=permission).delete()
        eligible = User.objects.using(db).filter(
            is_staff=True, is_active=True, account_status='active', groups__name='Administración',
        )
        stale = User.user_permissions.through.objects.using(db).filter(permission=permission).exclude(
            user_id__in=eligible.values('pk'),
        )
        for user_id in stale.values_list('user_id', flat=True):
            AuditEvent.objects.using(db).create(
                entity='accounts.User', entity_id=str(user_id), action='configuration.permission.revoked',
                source='automatic', metadata={'permission': f'configuration.{code}', 'reason': 'migration'},
            )
        stale.delete()


def remove_general_permission(apps, schema_editor):
    # The original group membership must come from the pre-deployment backup.
    apps.get_model('auth', 'Permission').objects.using(schema_editor.connection.alias).filter(
        content_type__app_label='configuration', content_type__model='emailconfiguration',
        codename='access_configuration',
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('configuration', '0002_emailconfiguration'),
        ('core', '0001_inclusive_role_names'),
        ('audit', '0001_initial'),
    ]
    operations = [
        migrations.AlterModelOptions(
            name='emailconfiguration',
            options={
                'verbose_name': 'configuración de correo electrónico',
                'verbose_name_plural': 'configuración de correo electrónico',
                'permissions': list(PERMISSIONS),
            },
        ),
        migrations.RunPython(individual_access, remove_general_permission),
    ]
