from django.db import models
from django.core.exceptions import ValidationError
from urllib.parse import urlencode

from core.models import ActiveModel


class RecyclingCenter(ActiveModel):
    class OperationalStatus(models.TextChoices):
        OPEN = 'open', 'Operativo'
        TEMPORARILY_CLOSED = 'temporarily_closed', 'Cierre temporal'
        CLOSED = 'closed', 'Cerrado'

    archived_at = models.DateTimeField(null=True, editable=False, db_index=True)
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, unique=True, allow_unicode=True)
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    schedule = models.TextField(blank=True)
    services = models.JSONField(default=list, blank=True)
    operational_status = models.CharField(
        max_length=32,
        choices=OperationalStatus.choices,
        default=OperationalStatus.OPEN,
        db_index=True,
    )
    public_information = models.TextField(blank=True)
    show_on_public_map = models.BooleanField('Mostrar en el mapa público', default=False, db_index=True)

    class Meta:
        ordering = ['name']
        permissions = [('archive_recyclingcenter', 'Puede archivar y trasladar puntos limpios')]
        constraints = [models.CheckConstraint(condition=models.Q(archived_at__isnull=True) | models.Q(is_active=False),
                                              name='locations_archived_center_inactive')]
        indexes = [
            models.Index(fields=['slug']),
            models.Index(fields=['operational_status', 'is_active']),
        ]

    def __str__(self):
        return self.name

    @property
    def has_coordinates(self):
        return self.latitude is not None and self.longitude is not None

    @property
    def directions_url(self):
        destination = f'{self.latitude},{self.longitude}' if self.has_coordinates else f'{self.name}, {self.address}, Tenerife'
        return 'https://www.google.com/maps/dir/?' + urlencode({'api': 1, 'destination': destination})

    def save(self, *args, **kwargs):
        from locations.locking import center_transaction
        with center_transaction():
            if self.pk and type(self).objects.filter(pk=self.pk, archived_at__isnull=False).exists():
                raise ValidationError('El punto limpio archivado es de solo lectura.')
            return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        errors = {}
        if (self.latitude is None) != (self.longitude is None):
            errors['latitude'] = 'Indica tanto la latitud como la longitud.'
        if self.latitude is not None and not -90 <= self.latitude <= 90:
            errors['latitude'] = 'La latitud debe estar entre -90 y 90.'
        if self.longitude is not None and not -180 <= self.longitude <= 180:
            errors['longitude'] = 'La longitud debe estar entre -180 y 180.'
        if self.show_on_public_map:
            if not self.address.strip():
                errors['address'] = 'Indica la dirección antes de publicar el centro.'
            if not self.has_coordinates:
                errors['show_on_public_map'] = 'Configura las coordenadas antes de publicar el centro.'
        if errors:
            raise ValidationError(errors)


class CenterArchive(models.Model):
    origin = models.OneToOneField(RecyclingCenter, on_delete=models.PROTECT, related_name='closure')
    destination = models.ForeignKey(RecyclingCenter, on_delete=models.PROTECT, related_name='incoming_closures')
    actor = models.ForeignKey('accounts.User', on_delete=models.PROTECT)
    occurred_at = models.DateTimeField(db_index=True)
    reason = models.TextField()
    move_staff = models.BooleanField()
    coordinated = models.BooleanField()
    impact_signature = models.CharField(max_length=64)
    report = models.JSONField()
    audit = models.OneToOneField('audit.AuditEvent', on_delete=models.PROTECT)

    class Meta:
        ordering = ['-occurred_at', '-pk']
        constraints = [models.CheckConstraint(condition=~models.Q(origin=models.F('destination')),
                                              name='locations_archive_distinct_centers')]


class ArchiveNotice(models.Model):
    archive = models.ForeignKey(CenterArchive, on_delete=models.PROTECT, related_name='notices')
    user = models.ForeignKey('accounts.User', on_delete=models.PROTECT)
    details = models.JSONField()
    sent_at = models.DateTimeField(null=True, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=120, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['archive', 'user'], name='locations_unique_archive_notice')]


def reference_center(center):
    """Follow recorded transfers only; a missing or circular chain cannot route work."""
    seen = set()
    while center.archived_at:
        if center.pk in seen:
            raise ValidationError('Revisa la cadena de puntos limpios de referencia.')
        seen.add(center.pk)
        closure = CenterArchive.objects.select_related('destination').filter(origin=center).first()
        if not closure:
            raise ValidationError('Falta el registro de traslado del punto limpio.')
        center = closure.destination
    return center
