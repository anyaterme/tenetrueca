from datetime import timedelta

from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from configuration.services import EmailConfigurationService
from locations.models import ArchiveNotice


def deliver_pending(archive_id=None):
    pending = ArchiveNotice.objects.filter(sent_at=None)
    if archive_id is not None:
        pending = pending.filter(archive_id=archive_id)
    for pk in pending.order_by('pk').values_list('pk', flat=True).iterator():
        with transaction.atomic():
            notice = ArchiveNotice.objects.select_for_update(of=('self',)).select_related(
                'archive__origin', 'archive__destination', 'user').get(pk=pk)
            if notice.sent_at:
                continue
            notice.attempts += 1
            try:
                with translation.override((notice.user.preferences or {}).get('language', 'es')):
                    html = render_to_string('locations/archive_email.html', {
                        'notice': notice, 'deadline': notice.archive.occurred_at + timedelta(days=7)})
                    message = EmailMultiAlternatives(
                        subject=_('Cambio de punto limpio en TRUEC@'), body=strip_tags(html).strip(),
                        to=[notice.user.email], **EmailConfigurationService.email_options())
                    message.extra_headers['Message-ID'] = f'<center-archive-{notice.archive_id}-{notice.pk}@tenetrueca.local>'
                    message.attach_alternative(html, 'text/html')
                    if not message.send():
                        raise RuntimeError('Delivery failed')
            except Exception as exc:
                notice.error = type(exc).__name__
            else:
                notice.sent_at, notice.error = timezone.now(), ''
            notice.save(update_fields=['sent_at', 'error', 'attempts'])
