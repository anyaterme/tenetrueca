"""Keep direct grants and their audit trail in step with Django's native relations."""
from contextvars import ContextVar

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models.signals import m2m_changed, post_save, pre_delete, pre_save
from django.dispatch import receiver

from accounts.models import User
from audit.models import AuditEvent
from configuration.permissions import configuration_permissions, eligible_for_configuration
from core.roles import ROLE_STAFF_ADMIN


audit_actor = ContextVar('configuration_audit_actor', default=None)
automatic_reason = ContextVar('configuration_automatic_reason', default=None)


def record_change(user_id, permission, operation, using):
    actor = audit_actor.get()
    reason = automatic_reason.get()
    AuditEvent.objects.using(using).create(
        actor_id=actor.pk if actor and actor.is_authenticated else None,
        entity='accounts.User',
        entity_id=str(user_id),
        action=f'configuration.permission.{operation}',
        source='automatic' if reason else 'manual',
        metadata={'permission': f'configuration.{permission}', **({'reason': reason} if reason else {})},
    )


def revoke_grants(users, reason, using):
    token = automatic_reason.set(reason)
    try:
        for user in users.order_by('pk').select_for_update():
            grants = list(configuration_permissions(using).filter(user=user))
            if grants:
                user.user_permissions.remove(*grants)
    finally:
        automatic_reason.reset(token)


@receiver(m2m_changed, sender=User.user_permissions.through)
def direct_permissions_changed(sender, instance, action, reverse, pk_set, using, **kwargs):
    if action not in {'pre_add', 'post_add', 'pre_remove', 'pre_clear'}:
        return
    if pk_set is not None and not pk_set:
        return

    permissions = configuration_permissions(using)
    users = User.objects.using(using)
    if reverse:
        permissions = permissions.filter(pk=instance.pk)
        users = users.filter(user_permissions=instance) if pk_set is None else users.filter(pk__in=pk_set)
    else:
        users = users.filter(pk=instance.pk)
        if pk_set is not None:
            permissions = permissions.filter(pk__in=pk_set)
    permissions = list(permissions)
    if not permissions:
        return

    for user in users.order_by('pk').select_for_update():
        for permission in permissions:
            if action in {'pre_remove', 'pre_clear'} and not user.user_permissions.filter(pk=permission.pk).exists():
                continue
            actor = audit_actor.get()
            if actor is not None and not actor.is_superuser and not automatic_reason.get():
                raise PermissionDenied
            if action == 'pre_add':
                # Admin forms may still submit previously selected permissions while demoting a user.
                # Django computes its missing IDs before the user row is locked.
                if not eligible_for_configuration(user) or user.user_permissions.filter(pk=permission.pk).exists():
                    pk_set.discard(user.pk if reverse else permission.pk)
            else:
                record_change(user.pk, permission.codename,
                              'granted' if action == 'post_add' else 'revoked', using)


@receiver(post_save, sender=User)
def account_changed(sender, instance, created, raw, update_fields, using, **kwargs):
    if raw or created or (update_fields and not {'is_active', 'is_staff', 'account_status'} & update_fields):
        return
    # Read persisted state because a partial save can leave unrelated attributes stale.
    revoked = User.objects.using(using).filter(pk=instance.pk).exclude(
        is_active=True, is_staff=True, account_status=User.AccountStatus.ACTIVE,
    )
    revoke_grants(revoked, 'account_ineligible', using)


@receiver(m2m_changed, sender=User.groups.through)
def role_removed(sender, instance, action, reverse, pk_set, using, **kwargs):
    if action not in {'pre_remove', 'pre_clear'}:
        return
    if reverse:
        if instance.name != ROLE_STAFF_ADMIN:
            return
        users = instance.user_set.using(using)
        if pk_set is not None:
            users = users.filter(pk__in=pk_set)
    else:
        groups = instance.groups.using(using).filter(name=ROLE_STAFF_ADMIN)
        if pk_set is not None:
            groups = groups.filter(pk__in=pk_set)
        if not groups.exists():
            return
        users = User.objects.using(using).filter(pk=instance.pk)
    revoke_grants(users, 'administration_role_removed', using)


@receiver(pre_delete, sender=User)
def account_deleted(sender, instance, using, **kwargs):
    # Cascading deletion of the implicit through table does not send m2m_changed.
    revoke_grants(User.objects.using(using).filter(pk=instance.pk), 'account_deleted', using)


@receiver(pre_delete, sender=Group)
def group_deleted(sender, instance, using, **kwargs):
    if instance.name == ROLE_STAFF_ADMIN:
        revoke_grants(instance.user_set.using(using), 'administration_role_deleted', using)


@receiver(pre_save, sender=Group)
def remember_group_name(sender, instance, using, raw, **kwargs):
    instance.was_administration = (
        not raw and instance.pk and instance.name != ROLE_STAFF_ADMIN
        and Group.objects.using(using).filter(pk=instance.pk, name=ROLE_STAFF_ADMIN).exists()
    )


@receiver(post_save, sender=Group)
def group_renamed(sender, instance, using, **kwargs):
    if getattr(instance, 'was_administration', False):
        with transaction.atomic(using=using):
            revoke_grants(instance.user_set.using(using), 'administration_role_renamed', using)
