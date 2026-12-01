from django.core.management.base import BaseCommand
from locations.archive_mail import deliver_pending
from locations.models import ArchiveNotice


class Command(BaseCommand):
    help = 'Reintenta los avisos pendientes de archivado de puntos limpios.'

    def add_arguments(self, parser):
        parser.add_argument('--archive', type=int)

    def handle(self, *args, **options):
        deliver_pending(options['archive'])
        pending = ArchiveNotice.objects.filter(sent_at=None)
        if options['archive']:
            pending = pending.filter(archive_id=options['archive'])
        self.stdout.write(f'Avisos pendientes: {pending.count()}')
