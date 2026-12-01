from locations.locking import center_transaction
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from accounts.managers import UserManager
from accounts.validators import normalize_nif_nie, validate_nif_nie
from core.models import TimeStampedModel


class User(AbstractUser):
    class AccountStatus(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        ACTIVE = 'active', 'Activa'
        SUSPENDED = 'suspended', 'Suspendida'
        DEACTIVATED = 'deactivated', 'Desactivada'

    class AuthSource(models.TextChoices):
        LOCAL = 'local', 'Local'
        EXTERNAL = 'external', 'Externa'

    username = models.CharField(
        'nombre de usuari@',
        max_length=150,
        null=True,
        blank=True,
        unique=True,
    )
    email = models.EmailField('email', unique=True)
    first_name = models.CharField('nombre', max_length=150)
    last_name = models.CharField('apellidos', max_length=150, blank=True)
    nif_nie = models.CharField(
        'NIF/NIE',
        max_length=32,
        blank=True,
        validators=[validate_nif_nie],
    )
    phone = models.CharField('telefono', max_length=32, blank=True)
    habitual_recycling_center = models.ForeignKey(
        'locations.RecyclingCenter',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='habitual_users',
    )
    account_status = models.CharField(
        max_length=20,
        choices=AccountStatus.choices,
        default=AccountStatus.PENDING,
        db_index=True,
    )
    external_auth_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    auth_source = models.CharField(
        max_length=16,
        choices=AuthSource.choices,
        default=AuthSource.LOCAL,
        db_index=True,
    )
    must_change_password = models.BooleanField(default=False)
    preferences = models.JSONField(default=dict, blank=True)
    consent_version = models.CharField(max_length=50, blank=True)
    consent_accepted_at = models.DateTimeField(null=True, blank=True)
    reconciled_from_user = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reconciled_accounts',
    )
    deactivated_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name']

    objects = UserManager()

    class Meta:
        permissions = [
            ('manage_staff', 'Puede gestionar miembros del equipo'),
        ]
        constraints = [
            models.UniqueConstraint(Lower('email'), name='accounts_user_email_ci_unique'),
            models.UniqueConstraint(Lower('username'), name='accounts_user_username_ci_unique'),
            models.UniqueConstraint(
                Lower('nif_nie'),
                condition=~Q(nif_nie=''),
                name='accounts_user_nif_nie_ci_unique',
            ),
        ]
        indexes = [
            models.Index(fields=['email']),
            models.Index(fields=['account_status']),
            models.Index(fields=['auth_source']),
        ]

    def __str__(self):
        return self.email

    @center_transaction()
    def save(self, *args, **kwargs):
        relevant = {'habitual_recycling_center', 'habitual_recycling_center_id', 'is_active', 'account_status'}
        fields = kwargs.get('update_fields')
        current = None
        if self.pk and (fields is None or relevant.intersection(fields)):
            current = type(self).objects.select_for_update().filter(pk=self.pk).values(
                'habitual_recycling_center_id', 'is_active', 'account_status').first()
        center_id = self.habitual_recycling_center_id
        if current and fields and not {'habitual_recycling_center', 'habitual_recycling_center_id'}.intersection(fields):
            center_id = current['habitual_recycling_center_id']
        if center_id and (fields is None or relevant.intersection(fields)):
            from locations.models import RecyclingCenter, reference_center
            center = RecyclingCenter.objects.get(pk=center_id)
            active = current['is_active'] if current and fields and 'is_active' not in fields else self.is_active
            status = current['account_status'] if current and fields and 'account_status' not in fields else self.account_status
            if center.archived_at and (not current or current['habitual_recycling_center_id'] != center.pk):
                raise ValidationError('El punto limpio está archivado.')
            if center.archived_at and active and status == self.AccountStatus.ACTIVE:
                target = reference_center(center)
                if not target.is_active or target.operational_status != target.OperationalStatus.OPEN:
                    raise ValidationError('Selecciona un punto limpio operativo para activar la cuenta.')
                self.habitual_recycling_center = target
                if fields is not None:
                    kwargs['update_fields'] = set(fields) | {'habitual_recycling_center'}
        self.email = self.__class__.objects.normalize_email(self.email).strip().lower()
        self.nif_nie = normalize_nif_nie(self.nif_nie)
        # Commit account eligibility and any resulting permission revocations together.
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            return super().save(*args, **kwargs)


class RegistrationVerificationToken(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='registration_verification_tokens',
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'used_at', 'expires_at']),
        ]

    def __str__(self):
        return f'Verificación de registro {self.pk} · {self.user}'


class MagicLoginToken(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='magic_login_tokens',
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    redirect_path = models.CharField(max_length=2048, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'used_at', 'expires_at']),
        ]

    def __str__(self):
        return f'Magic link {self.pk} · {self.user}'


class UserCenterAccess(TimeStampedModel):
    class ScopeRole(models.TextChoices):
        OPERATOR = 'operator', 'Operaciones de punto limpio'
        SUPERVISOR = 'supervisor', 'Supervisión de punto limpio'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='center_accesses')
    center = models.ForeignKey('locations.RecyclingCenter', on_delete=models.CASCADE, related_name='staff_accesses')
    role = models.CharField(max_length=20, choices=ScopeRole.choices)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'center', 'role'], name='unique_user_center_role')
        ]
        indexes = [
            models.Index(fields=['user', 'is_active']),
            models.Index(fields=['center', 'role', 'is_active']),
        ]

    def clean(self):
        super().clean()
        if not self.is_active or not self.user_id:
            return
        from locations.models import RecyclingCenter
        if RecyclingCenter.objects.filter(pk=self.center_id, archived_at__isnull=False).exists():
            raise ValidationError('El punto limpio está archivado.')
        from core.roles import ROLE_STAFF_MANAGER

        if not self.user.groups.filter(name=ROLE_STAFF_MANAGER).exists():
            return
        conflicting = UserCenterAccess.objects.filter(
            user_id=self.user_id,
            is_active=True,
        ).exclude(center_id=self.center_id)
        if self.pk:
            conflicting = conflicting.exclude(pk=self.pk)
        if conflicting.exists():
            raise ValidationError(
                'Una persona gestora no puede tener más de un punto limpio activo.'
            )

    @center_transaction()
    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.user} - {self.center} ({self.role})'
