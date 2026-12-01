from collections import defaultdict
from uuid import UUID

import django.db.models.deletion
from django.db import migrations, models


def restore_evidenced_centers(apps, schema_editor):
    alias = schema_editor.connection.alias
    reservations = apps.get_model('reservations', 'Reservation').objects.using(alias)
    events = apps.get_model('audit', 'AuditEvent').objects.using(alias)
    operations = apps.get_model('operations', 'Operation').objects.using(alias)
    centers = set(apps.get_model('locations', 'RecyclingCenter').objects.using(alias).values_list('pk', flat=True))
    evidence = defaultdict(set)

    def record(identifier, center_id):
        try:
            key = UUID(str(identifier))
        except ValueError:
            return
        if center_id in centers:
            evidence[key].add(center_id)

    for identifier, metadata in events.filter(entity='Reservation', action__in=[
            'reservations.cancelled', 'reservations.expired']).values_list('entity_id', 'metadata').iterator():
        record(identifier, metadata.get('center_id'))
    for center_id, metadata in operations.filter(operation_type='reservation', status='cancelled').values_list(
            'center_id', 'metadata').iterator():
        record(metadata.get('reservation_public_id'), center_id)
    for identifier, matches in evidence.items():
        if len(matches) == 1:
            reservations.filter(public_id=identifier, status__in=['cancelled', 'expired'], closed_center=None).update(
                closed_center_id=next(iter(matches)))


class Migration(migrations.Migration):
    dependencies = [
        ('locations', '0004_center_archive'),
        ('operations', '0001_initial'),
        ('reservations', '0002_qr_and_pickup_fields'),
    ]
    operations = [
        migrations.AddField(
            model_name='reservation',
            name='closed_center',
            field=models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='closed_reservations', to='locations.recyclingcenter'),
        ),
        migrations.RunPython(restore_evidenced_centers, migrations.RunPython.noop),
    ]
