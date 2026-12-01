"""The report describes membership at closure time, independently of future moves."""
from collections import defaultdict
from datetime import timedelta
from hashlib import sha256
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from accounts.models import User, UserCenterAccess
from audit.models import AuditEvent
from catalog.models import ReusableObject
from core.permissions import publication_operational_center
from core.roles import ROLE_CITIZEN, ROLE_DEFINITIONS, ROLE_STAFF_MANAGER
from inventory.models import ReceptionInspection
from locations.locking import center_transaction
from locations.models import ArchiveNotice, CenterArchive, RecyclingCenter
from locations.permissions import can_archive
from publications.models import Publication
from reservations.models import Reservation
from reservations.services import expire_reservation

LABELS = {
    'available': gettext_lazy('Artículos disponibles'), 'reserved': gettext_lazy('Artículos reservados'),
    'validation': gettext_lazy('Artículos pendientes de validación'), 'review': gettext_lazy('Publicaciones en revisión o con cambios'),
    'receipt': gettext_lazy('Publicaciones pendientes de recepción'), 'citizens': gettext_lazy('Ciudadanos activos'),
    'inactive': gettext_lazy('Ciudadanos inactivos o suspendidos'), 'operator': gettext_lazy('Asignaciones de operaciones'),
    'supervisor': gettext_lazy('Asignaciones de supervisión'), 'reservations': gettext_lazy('Reservas vigentes'),
    'expired': gettext_lazy('Reservas vencidas pendientes de cierre'), 'pending_raee': gettext_lazy('RAEE pendientes de recepción'),
    'received_raee': gettext_lazy('RAEE recibidos pendientes de transferencia'), 'retained': gettext_lazy('Artículos que permanecen en el histórico'),
}


class ImpactChanged(ValidationError):
    pass


def destinations(origin_id):
    return RecyclingCenter.objects.filter(is_active=True, operational_status='open', archived_at=None).exclude(pk=origin_id)


def rows(queryset, *fields):
    return list(queryset.order_by('pk').values('pk', *fields))


def impact(origin, destination, now):
    if origin.archived_at or not destinations(origin.pk).filter(pk=destination.pk).exists():
        raise ValidationError(_('Selecciona otro punto limpio activo y operativo.'))
    items = rows(ReusableObject.objects.filter(center=origin), 'status', 'publication_id', 'receipt_destination',
                 'internal_location', 'updated_at')
    pending = Publication.objects.alias(route=publication_operational_center()).filter(
        route=origin.pk, status__in=['pending_review', 'changes_requested', 'approved'], inventory_object=None)
    terminal = rows(Publication.objects.alias(route=publication_operational_center()).filter(
        route=origin.pk, status__in=['withdrawn', 'rejected'], inventory_object=None),
        'status', 'category__destination')
    publications = rows(pending, 'status', 'category__destination', 'submitter_id', 'updated_at', 'title')
    citizens = rows(User.objects.filter(habitual_recycling_center=origin, is_staff=False, is_superuser=False)
                    .exclude(groups__name__in=[role.name for role in ROLE_DEFINITIONS if role.name != ROLE_CITIZEN])
                    .exclude(center_accesses__is_active=True),
                    'account_status', 'is_active')
    staff = rows(UserCenterAccess.objects.filter(center=origin, is_active=True), 'role', 'user_id')
    staff_ids = {r['user_id'] for r in staff}
    other_access = rows(UserCenterAccess.objects.filter(user_id__in=staff_ids).exclude(center=origin),
                        'role', 'center_id', 'user_id', 'is_active')
    managers = sorted(User.objects.filter(pk__in=staff_ids, groups__name=ROLE_STAFF_MANAGER).values_list('pk', flat=True))
    active_status = ['pending', 'pending_validation', 'available', 'reserved', 'transfer']
    moving = [r for r in items if r['status'] in active_status]
    reservations = rows(Reservation.objects.filter(inventory_item_id__in=[r['pk'] for r in moving], status='active'),
                        'inventory_item_id', 'inventory_item__title', 'user_id', 'expires_at', 'qr_invalidated_at')
    for row in reservations:
        row['valid'] = row['expires_at'] > now and not row['qr_invalidated_at']
        if row['qr_invalidated_at'] and row['expires_at'] > now:
            raise ValidationError(_('Revisa la reserva activa cuyo QR está invalidado.'))
    inspections = rows(ReceptionInspection.objects.filter(publication__in=pending), 'decision', 'inspected_at')
    active = [r['pk'] for r in citizens if r['account_status'] == 'active' and r['is_active']]
    facts = dict(items=items, terminal=terminal, publications=publications, citizens=citizens, staff=staff, other_access=other_access,
                 managers=managers, reservations=reservations, inspections=inspections,
                 centers=[[c.pk, c.name, c.address, c.schedule, c.is_active, c.operational_status] for c in (origin, destination)])
    signature = sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()
    active_ids = set(active)
    groups = dict(
        available=[r['pk'] for r in moving if r['status'] == 'available'],
        reserved=[r['pk'] for r in moving if r['status'] == 'reserved'],
        validation=[r['pk'] for r in moving if r['status'] in ('pending', 'pending_validation')],
        review=[r['pk'] for r in publications if r['status'] != 'approved'],
        receipt=[r['pk'] for r in publications if r['status'] == 'approved'],
        citizens=active, inactive=[r['pk'] for r in citizens if r['pk'] not in active_ids],
        operator=[r['pk'] for r in staff if r['role'] == 'operator'],
        supervisor=[r['pk'] for r in staff if r['role'] == 'supervisor'],
        reservations=[r['pk'] for r in reservations if r['valid']], expired=[r['pk'] for r in reservations if not r['valid']],
        pending_raee=[r['pk'] for r in publications if r['status'] == 'approved' and r['category__destination'] == 'recycling'],
        received_raee=[r['pk'] for r in moving if r['status'] == 'transfer'],
        retained=[r['pk'] for r in items if r['status'] not in active_status],
    )
    conflicts = sorted({r['user_id'] for r in other_access if r['is_active'] and
                        r['center_id'] != destination.pk and r['user_id'] in managers})
    return dict(signature=signature, groups=groups, conflicts=conflicts, moving=moving,
                publications=publications, terminal=[r['pk'] for r in terminal], reservations=reservations, staff=staff)


def archive_center(*, actor, origin_id, destination_id, signature, move_staff, reason, coordinated, confirmed):
    with center_transaction(exclusive=True):
        # The identity editor also writes the user first. Hold the actor's role and
        # direct grant until commit so a concurrent revocation is ordered with the closure.
        if not actor.is_authenticated:
            raise PermissionDenied
        User.objects.select_for_update().get(pk=actor.pk)
        list(User.groups.through.objects.select_for_update(of=('self',)).filter(user_id=actor.pk, group__name='Administración')
             .values_list('pk', flat=True))
        list(User.user_permissions.through.objects.select_for_update(of=('self',)).filter(
            user_id=actor.pk, permission__codename='archive_recyclingcenter').values_list('pk', flat=True))
        if not can_archive(actor):
            raise PermissionDenied
        if not (reason.strip() and coordinated and confirmed):
            raise ValidationError(_('Indica el motivo y confirma el traslado físico y el archivado.'))
        centers = {c.pk: c for c in RecyclingCenter.objects.select_for_update().filter(
            pk__in=[origin_id, destination_id]).order_by('pk')}
        if origin_id not in centers or destination_id not in centers or origin_id == destination_id:
            raise ValidationError(_('Selecciona otro punto limpio activo y operativo.'))
        origin, destination = centers[origin_id], centers[destination_id]
        existing = CenterArchive.objects.filter(origin=origin).first()
        if existing:
            if (existing.actor_id, existing.destination_id, existing.impact_signature, existing.move_staff) == (
                    actor.pk, destination_id, signature, move_staff):
                return existing
            raise ValidationError(_('El punto limpio ya está archivado.'))
        now = timezone.now()
        data = impact(origin, destination, now)
        if signature != data['signature']:
            raise ImpactChanged(_('El impacto ha cambiado. Revisa el resumen actualizado y vuelve a confirmar.'))
        if move_staff and data['conflicts']:
            raise ValidationError(_('Resuelve los conflictos de asignación o elige desactivar las asignaciones.'))
        groups = data['groups']
        moved = [r['pk'] for r in data['moving']]
        routed = {r['publication_id'] for r in data['moving'] if r['publication_id']}
        routed.update(r['pk'] for r in data['publications'])
        for pk in groups['expired']:
            expire_reservation(reservation_id=pk, now=now)
        ReusableObject.objects.filter(pk__in=moved).update(center=destination, internal_location='', updated_at=now)
        # An expired reservation at a temporarily closed origin could not release its item there.
        from reservations.services import _item_can_return_to_catalog
        expired_items = [r['inventory_item_id'] for r in data['reservations'] if not r['valid']]
        for item in ReusableObject.objects.filter(pk__in=expired_items, status='reserved').select_related(
                'publication__category', 'center'):
            if _item_can_return_to_catalog(item):
                item.status = 'available'
                item.save(update_fields=['status', 'updated_at'])
        Publication.objects.filter(pk__in=routed).update(routed_center=destination)
        # A closed case keeps its last assigned center when the citizen's profile moves.
        Publication.objects.filter(pk__in=data['terminal']).update(routed_center=origin)
        User.objects.filter(pk__in=groups['citizens']).update(habitual_recycling_center=destination)
        notices = defaultdict(dict)
        for pk in groups['citizens']:
            notices[pk]['habitual'] = True
        deadline = now + timedelta(days=7)
        changes = []
        for row in data['reservations']:
            if row['valid']:
                changes.append(dict(id=row['pk'], before=row['expires_at'].isoformat(), after=deadline.isoformat()))
                notices[row['user_id']].setdefault('reservations', []).append(row['inventory_item__title'])
        Reservation.objects.filter(pk__in=groups['reservations']).update(expires_at=deadline, updated_at=now)
        for row in data['publications']:
            notices[row['submitter_id']].setdefault('publications', []).append(row['title'])
        UserCenterAccess.objects.filter(pk__in=groups['operator'] + groups['supervisor']).update(is_active=False, updated_at=now)
        assignments = []
        for row in data['staff']:
            assignment_id = None
            if move_staff:
                assignment, _created = UserCenterAccess.objects.update_or_create(
                    center=destination, user_id=row['user_id'], role=row['role'], defaults={'is_active': True})
                assignment_id = assignment.pk
            assignments.append(dict(origin=row['pk'], user=row['user_id'], role=row['role'], destination=assignment_id))
        report = dict(groups=groups, counts={k: len(v) for k, v in groups.items()}, moved=moved, routed=sorted(routed),
                      assignments=assignments, deadlines=changes, retained_publications=data['terminal'], result='success',
                      origin_name=origin.name, destination_name=destination.name,
                      destination_address=destination.address, destination_schedule=destination.schedule)
        event = AuditEvent.objects.create(actor=actor, action='center.archived', entity='RecyclingCenter',
                                         entity_id=str(origin.pk), source='backoffice', metadata={
                                             'destination_id': destination.pk, 'counts': report['counts']})
        archive = CenterArchive.objects.create(origin=origin, destination=destination, actor=actor, occurred_at=now,
                                              reason=reason.strip(), move_staff=move_staff, coordinated=True,
                                              impact_signature=signature, report=report, audit=event)
        RecyclingCenter.objects.filter(pk=origin.pk).update(archived_at=now, is_active=False, updated_at=now)
        ArchiveNotice.objects.bulk_create([ArchiveNotice(archive=archive, user_id=user_id, details=details)
                                          for user_id, details in notices.items()])
        if notices:
            from locations.archive_mail import deliver_pending
            transaction.on_commit(lambda: deliver_pending(archive.pk), robust=True)
        return archive
