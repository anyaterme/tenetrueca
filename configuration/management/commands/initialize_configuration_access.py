from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from accounts.models import User
from audit.models import AuditEvent
from configuration.permissions import (
    ACCESS_CONFIGURATION, MANAGE_EMAIL, configuration_permissions,
    direct_configuration_grants, eligible_for_configuration,
)
from core.roles import ROLE_STAFF_ADMIN


class Command(BaseCommand):
    help = 'Inicializa una sola vez los permisos individuales de Configuración. Por defecto simula.'

    def add_arguments(self, parser):
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--dry-run', action='store_true', help='Muestra las cuentas y concesiones pendientes.')
        modes.add_argument('--apply', action='store_true', help='Confirma las concesiones y cierra la inicialización.')
        parser.add_argument('--expect-grants', type=int, metavar='N',
                            help='Con --apply, exige que haya exactamente N concesiones pendientes.')

    @transaction.atomic
    def handle(self, *args, **options):
        apply = options['apply']
        expected = options['expect_grants']
        if apply and options['dry_run']:
            raise CommandError('Elige un solo modo de ejecución.')
        if expected is not None and (not apply or expected < 0):
            raise CommandError('--expect-grants requiere --apply y un entero mayor o igual a cero.')
        if ('configuration', '0003_individual_access') not in MigrationRecorder(connection).applied_migrations():
            raise CommandError('Aplica primero la migración configuration.0003_individual_access.')

        # Serialize deployments before reading the completion event, even for an empty cohort.
        groups = Group.objects.select_for_update() if apply else Group.objects.all()
        try:
            role = groups.get(name=ROLE_STAFF_ADMIN)
        except Group.DoesNotExist:
            raise CommandError('Falta el grupo Administración.') from None
        if AuditEvent.objects.filter(action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED).exists():
            return 'Inicialización ya cerrada. Cero concesiones.'

        permissions = list(configuration_permissions().filter(
            content_type__model='emailconfiguration', codename__in=(ACCESS_CONFIGURATION, MANAGE_EMAIL),
        ).order_by('codename'))
        if len(permissions) != 2:
            raise CommandError('Faltan permisos de Configuración. Revisa las migraciones.')
        if Group.objects.filter(permissions__in=permissions).exists():
            raise CommandError('Hay permisos de Configuración asignados a grupos. Revisa las asignaciones.')

        permission_ids = [p.pk for p in permissions]
        members = User.objects.filter(groups=role).order_by('pk')
        if apply:
            members = members.select_for_update(of=('self',))
        pending = {}
        for user in members:
            if eligible_for_configuration(user):
                current = set(user.user_permissions.filter(pk__in=permission_ids).values_list('pk', flat=True))
                missing = [p for p in permissions if p.pk not in current]
                pending[user] = missing
                detail = ', '.join(p.codename for p in missing) or 'ambos permisos presentes'
                self.stdout.write(f'Cuenta {user.pk} — {detail}')

        grants = sum(len(missing) for missing in pending.values())
        self.stdout.write(f'Cuentas elegibles: {len(pending)}. Concesiones pendientes: {grants}.')
        if not apply:
            return 'Simulación completada.'
        if expected is not None and expected != grants:
            raise CommandError(f'Se esperaban {expected} concesiones y hay {grants}. Repite la simulación.')

        for user, missing in pending.items():
            if missing:
                user.user_permissions.add(*missing)
                if not {ACCESS_CONFIGURATION, MANAGE_EMAIL} <= direct_configuration_grants(user):
                    raise CommandError(f'No se pudo completar la asignación a la cuenta {user.pk}.')
        # The M2M signal audits each new grant. Commit the seal even when zero grants were needed.
        AuditEvent.objects.create(
            action=AuditEvent.CONFIGURATION_ACCESS_INITIALIZED, entity='configuration',
            entity_id='initial_access', source='initialize_configuration_access',
            metadata={'eligible_accounts': len(pending), 'new_grants': grants},
        )
        return f'Inicialización cerrada. Concesiones realizadas: {grants}.'
