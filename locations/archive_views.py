from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods

from audit.models import AuditEvent
from accounts.models import User
from catalog.models import ReusableObject
from core.permissions import user_can_manage_users, user_can_manage_staff
from inventory.models import ReceptionInspection
from locations.archive import LABELS, ImpactChanged, archive_center, destinations, impact
from locations.models import CenterArchive, RecyclingCenter, reference_center
from locations.permissions import can_archive, center_permission_required
from operations.models import Operation
from publications.models import Publication
from reservations.models import Reservation

SALT = 'locations.archive.wizard.v1'


class DestinationForm(forms.Form):
    destination = forms.ModelChoiceField(RecyclingCenter.objects.none(), label=gettext_lazy('Punto limpio de destino'),
                                        empty_label=gettext_lazy('Selecciona un punto limpio'))

    def __init__(self, *args, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['destination'].queryset = choices


class ConfirmForm(forms.Form):
    reason = forms.CharField(label=gettext_lazy('Motivo del archivado'), max_length=2000, widget=forms.Textarea(attrs={'rows': 3}))
    coordinated = forms.BooleanField(label=gettext_lazy('He coordinado el traslado físico y los artículos estarán disponibles en el destino.'))
    confirmed = forms.BooleanField(label=gettext_lazy('Confirmo el archivado definitivo y el traslado de los registros indicados.'))


def _token(user, origin, dest, data, policy=None):
    return signing.dumps([user.pk, origin.pk, dest.pk, data['signature'], policy], salt=SALT)


def _counts(groups):
    return [(label, len(groups[key])) for key, label in LABELS.items()]


@login_required
@require_http_methods(['GET', 'POST'])
def wizard(request, pk):
    if not can_archive(request.user):
        raise PermissionDenied
    origin = get_object_or_404(RecyclingCenter, pk=pk)
    stage = request.POST.get('stage', 'select')
    choices = destinations(pk)
    destination_form = DestinationForm(request.POST or None, choices=choices)
    context = dict(origin=origin, choices=choices, destination_form=destination_form, staff_section='centers', step=1)
    if stage in ('policy', 'commit'):
        try:
            user_id, source, dest, signature, policy = signing.loads(request.POST.get('token', ''), salt=SALT)
        except (signing.BadSignature, ValueError, TypeError):
            raise PermissionDenied
        if (user_id, source) != (request.user.pk, pk):
            raise PermissionDenied
        destination = get_object_or_404(RecyclingCenter, pk=dest)
        if stage == 'commit':
            if policy not in ('move', 'deactivate'):
                raise PermissionDenied
            form = ConfirmForm(request.POST)
            if form.is_valid():
                try:
                    result = archive_center(actor=request.user, origin_id=pk, destination_id=dest, signature=signature,
                                            move_staff=policy == 'move', **form.cleaned_data)
                except ImpactChanged as error:
                    messages.warning(request, error.messages[0])
                    stage = 'preview'
                except ValidationError as error:
                    messages.error(request, error.messages[0])
                    return redirect('locations:manage_list' if origin.archived_at else 'locations:wizard',
                                    **({} if origin.archived_at else {'pk': pk}))
                else:
                    messages.success(request, _('Punto limpio archivado. El traslado se ha completado.'))
                    return redirect('locations:archive_detail', pk=result.origin_id)
    elif stage == 'preview':
        if not destination_form.is_valid():
            messages.error(request, _('Selecciona otro punto limpio activo y operativo.'))
            return redirect('locations:wizard', pk=pk)
        destination = destination_form.cleaned_data['destination']
    elif stage != 'select':
        raise PermissionDenied
    if origin.archived_at:
        return redirect('locations:archive_detail', pk=pk)
    if stage != 'select':
        try:
            data = impact(origin, destination, timezone.now())
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect('locations:wizard', pk=pk)
        context.update(step=2, destination=destination, counts=_counts(data['groups']), conflicts=data['conflicts'],
                       token=_token(request.user, origin, destination, data))
        if stage == 'policy':
            if policy is not None:
                raise PermissionDenied
            policy = request.POST.get('policy')
            if policy not in ('deactivate', 'move'):
                raise PermissionDenied
            if data['signature'] != signature:
                messages.warning(request, _('El impacto ha cambiado. Revisa el resumen actualizado y vuelve a confirmar.'))
            elif policy == 'move' and data['conflicts']:
                messages.error(request, _('Resuelve los conflictos de asignación o elige desactivar las asignaciones.'))
            else:
                context.update(step=3, form=ConfirmForm())
        elif stage == 'commit' and signature == data['signature']:
            context.update(step=3, form=form)
        if context['step'] == 3:
            context.update(policy=policy, token=_token(request.user, origin, destination, data, policy))
    return render(request, 'locations/archive_wizard.html', context)


def _page(request, rows):
    paginator = Paginator(rows, 25)
    page = paginator.get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return dict(page_obj=page, paginator=paginator, page_range=paginator.get_elided_page_range(page.number),
                preserved_query=params.urlencode())


class HistoryFilter(forms.Form):
    q = forms.CharField(required=False, label=gettext_lazy('Nombre o dirección'))
    destination = forms.ModelChoiceField(RecyclingCenter.objects.all(), required=False, label=gettext_lazy('Destino'))
    since = forms.DateField(required=False, label=gettext_lazy('Archivado desde'), widget=forms.DateInput(attrs={'type':'date'}))
    until = forms.DateField(required=False, label=gettext_lazy('Archivado hasta'), widget=forms.DateInput(attrs={'type':'date'}))


@login_required
@center_permission_required('view')
@require_GET
def history(request):
    form = HistoryFilter(request.GET)
    archives = CenterArchive.objects.select_related('origin', 'destination', 'actor')
    if form.is_valid():
        f = form.cleaned_data
        if f['q']:
            archives = archives.filter(Q(origin__name__icontains=f['q']) | Q(origin__address__icontains=f['q']))
        if f['destination']:
            archives = archives.filter(destination=f['destination'])
        for key, lookup in [('since', 'gte'), ('until', 'lte')]:
            if f[key]:
                archives = archives.filter(**{'occurred_at__date__' + lookup: f[key]})
    else:
        archives = archives.none()
    return render(request, 'locations/archive_history.html', dict(form=form, staff_section='centers', **_page(request, archives)))


@login_required
@center_permission_required('view')
@require_GET
def archive_detail(request, pk):
    archive = get_object_or_404(CenterArchive.objects.select_related('origin','destination','actor','audit'), origin_id=pk)
    groups = archive.report['groups']
    tabs = {
        'moved': (_('Artículos trasladados'), ReusableObject.objects.filter(pk__in=archive.report['moved'])),
        'retained': (_('Inventario histórico'), ReusableObject.objects.filter(pk__in=groups['retained'])),
        'publications': (_('Publicaciones trasladadas'), Publication.objects.filter(pk__in=groups['review'] + groups['receipt'])),
        'closed_publications': (_('Publicaciones finalizadas'), Publication.objects.filter(
            pk__in=archive.report['retained_publications'])),
        'inspections': (_('Recepciones e inspecciones'), ReceptionInspection.objects.filter(center_id=pk).select_related('publication', 'center')),
        'pickups': (_('Retiradas'), Operation.objects.filter(center_id=pk, operation_type='pickup').select_related('reusable_object')),
        'reservations': (_('Reservas finalizadas'), Reservation.objects.filter(Q(closed_center_id=pk) | Q(pickup_center_id=pk)).exclude(status='active').select_related('inventory_item', 'user')),
        'raee': (_('Operaciones RAEE'), Operation.objects.filter(center_id=pk, reusable_object__receipt_destination='recycling')),
    }
    tabs['transfers'] = (_('Transferencias a planta'), AuditEvent.objects.filter(
        action='inventory.transfer.completed', metadata__center_id=pk))
    if user_can_manage_users(request.user):
        tabs['users'] = (_('Ciudadanos en el momento del cierre'), User.objects.filter(pk__in=groups['citizens'] + groups['inactive']).order_by('pk'))
    if user_can_manage_staff(request.user):
        tabs['staff'] = (_('Asignaciones en el momento del cierre'), archive.origin.staff_accesses.select_related('user', 'center').order_by('pk'))
    section = request.GET.get('section', 'moved')
    if section not in tabs:
        raise PermissionDenied
    title, records = tabs[section]
    return render(request, 'locations/archive_detail.html', dict(
        archive=archive, destination=reference_center(archive.destination), staff_section='centers',
        counts=_counts(groups), section=section, title=title, tabs=[(k,v[0]) for k,v in tabs.items()],
        **_page(request, records)))


@login_required
@center_permission_required('view')
@require_GET
def archive_report(request, pk):
    archive = get_object_or_404(CenterArchive.objects.select_related('origin', 'destination', 'actor','audit'), origin_id=pk)
    return render(request, 'locations/archive_report.html', {
        'archive': archive, 'staff_section':'centers', 'counts': _counts(archive.report['groups']),
        'identifiers': [(label, archive.report['groups'][key]) for key,label in LABELS.items()
                        if (key not in ('citizens','inactive') or user_can_manage_users(request.user))
                        and (key not in ('supervisor','operator') or user_can_manage_staff(request.user))],
        'pending': archive.notices.filter(sent_at=None).count(),
        'failed': archive.notices.exclude(error='').count()})
