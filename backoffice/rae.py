from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Case, CharField, Exists, F, OuterRef, Q, Subquery, Value, When
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from assistant.models import PublicationEvaluation
from audit.models import AuditEvent
from backoffice.center_filter import get_admin_center_filter
from backoffice.forms import RaeFilterForm
from catalog.models import Destination
from core.permissions import (
    allowed_reception_centers, publication_operational_center,
    user_can_moderate, user_is_administrator,
)
from inventory.models import ReceptionInspection
from locations.models import RecyclingCenter
from publications.models import Publication, PublicationPhoto
from publications.views import serve_publication_photo


def _centers(request):
    if user_is_administrator(request.user):
        selection = get_admin_center_filter(request)
        if selection.is_active:
            return RecyclingCenter.objects.filter(pk__in=selection.center_ids)
        return RecyclingCenter.objects.all()
    centers = allowed_reception_centers(request.user)
    if not centers.exists():
        raise PermissionDenied
    return centers


def _submission_events():
    # A reused preanalysis is bound to the exact confirmed content. An unused
    # suggestion or an earlier draft is not evidence of the submitted destination.
    evaluation = PublicationEvaluation.objects.annotate(
        text_id=Cast('pk', CharField()), text_publication_id=Cast('publication_id', CharField()),
        destination=KT('snapshot__classification__destination'),
    ).filter(text_id=OuterRef('evaluation_id'), text_publication_id=OuterRef('entity_id'))
    return AuditEvent.objects.filter(entity='Publication', action='publication.submitted').annotate(
        evaluation_id=KT('metadata__preanalysis_id'),
        submitted_destination=Coalesce(
            KT('metadata__destination'),
            Case(When(metadata__preanalysis_reused=True,
                      then=Subquery(evaluation.values('destination')[:1]))),
            output_field=CharField(),
        ),
    )


def _publications(request, centers):
    inspections = ReceptionInspection.objects.filter(publication_id=OuterRef('pk'))
    events = AuditEvent.objects.filter(entity='Publication', entity_id=Cast(OuterRef('pk'), CharField()))
    submissions = _submission_events().filter(entity_id=Cast(OuterRef('pk'), CharField()))
    previous_submission = AuditEvent.objects.filter(
        entity='Publication', entity_id=OuterRef('entity_id'), action='publication.submitted',
        created_at__lt=OuterRef('created_at'),
    ).annotate(category_text=KT('after__category_id')).order_by('-created_at', '-pk')
    past_transfer = events.alias(
        previous_category=Subquery(previous_submission.values('category_text')[:1]),
    ).filter(
        Q(action='inventory.reception.rejected', metadata__destination=Destination.RECYCLING)
        | Q(action__in=['publication.updated', 'publication.submitted'],
            before__status=Publication.Status.CHANGES_REQUESTED, before__destination=Destination.RECYCLING,
            previous_category=KT('before__category_id'))
    )
    # Edits saved while changes are requested are drafts until the next submission.
    unsent_category_change = events.filter(
        action='publication.updated', before__status=Publication.Status.CHANGES_REQUESTED,
        created_at__gte=OuterRef('submitted_at'),
    ).exclude(before__category_id=F('after__category_id'))
    reviewed_transfer = PublicationEvaluation.objects.filter(
        publication_id=OuterRef('pk'), origin='review', snapshot__classification__destination=Destination.RECYCLING,
    )
    rows = Publication.objects.annotate(operational_center_id=publication_operational_center())
    if not user_is_administrator(request.user) or get_admin_center_filter(request).is_active:
        rows = rows.filter(operational_center_id__in=centers)
    sent = (Q(submitted_at__isnull=False) | Q(inventory_object__isnull=False)
            | Q(status__in=[Publication.Status.PENDING_REVIEW, Publication.Status.CHANGES_REQUESTED,
                            Publication.Status.APPROVED, Publication.Status.REJECTED])
            | Q(Exists(submissions)) | Q(Exists(inspections)))
    transfer = (Q(inventory_object__receipt_destination=Destination.RECYCLING)
                | (Q(category__destination=Destination.RECYCLING) & ~Q(Exists(unsent_category_change)))
                | Q(Exists(past_transfer)) | Q(Exists(reviewed_transfer))
                | Q(Exists(submissions.filter(submitted_destination=Destination.RECYCLING))))
    return rows.filter(sent, transfer).select_related(
        'category', 'submitter__habitual_recycling_center', 'routed_center', 'inventory_object__center',
    ).annotate(
        receiving_center_name=Subquery(inspections.filter(decision='accepted').values('center__name')[:1]),
        reception_state=Coalesce(
            Subquery(inspections.order_by('-inspected_at', '-pk').values('decision')[:1]),
            Case(When(inventory_object__isnull=False, then=Value('accepted')),
                 When(status=Publication.Status.APPROVED, then=Value('pending')),
                 default=Value('not_due')),
        ),
    )


def _filtered(rows, data):
    if data['center']:
        rows = rows.filter(operational_center_id=data['center'].pk)
    if data['review']:
        rows = rows.filter(status=data['review'])
    if data['reception']:
        rows = rows.filter(reception_state=data['reception'])
    if query := data['q']:
        rows = rows.alias(publication_id_text=Cast('pk', CharField())).filter(
            Q(title__icontains=query) | Q(publication_id_text=query) | Q(inventory_object__reference__iexact=query)
        )
    date_range = {op: data[field] for field, op in [('date_from', 'gte'), ('date_to', 'lte')] if data[field]}
    if date_range:
        if data['date_field'] == 'inspection':
            attempts = ReceptionInspection.objects.filter(publication_id=OuterRef('pk'), **{
                f'inspected_at__date__{op}': day for op, day in date_range.items()
            })
            rows = rows.filter(Exists(attempts))
        else:
            submissions = AuditEvent.objects.filter(entity='Publication', entity_id=Cast(OuterRef('pk'), CharField()),
                                                   action='publication.submitted', **{
                f'created_at__date__{op}': day for op, day in date_range.items()
            })
            rows = rows.filter(Q(Exists(submissions)) | Q(**{
                f'submitted_at__date__{op}': day for op, day in date_range.items()
            }))
    return rows


@login_required
@require_safe
@never_cache
def rae_list(request):
    centers = _centers(request)
    form = RaeFilterForm(request.GET, centers=centers)
    rows = _publications(request, centers)
    rows = _filtered(rows, form.cleaned_data) if form.is_valid() else rows.none()
    paginator = Paginator(rows.order_by(F('submitted_at').desc(nulls_last=True), '-pk'), settings.RECEPTION_PAGE_SIZE)
    page = paginator.get_page(request.GET.get('page'))
    for publication in page:
        publication.reception_label = RaeFilterForm.Reception(publication.reception_state).label
    query = request.GET.copy()
    query.pop('page', None)
    return render(request, 'backoffice/rae_list.html', {
        'staff_section': 'rae', 'filter_form': form, 'page_obj': page, 'paginator': paginator,
        'page_range': paginator.get_elided_page_range(page.number), 'preserved_query': query.urlencode(),
    })


def _history(publication):
    entries = []
    unknown = 'Sin constancia'
    destinations = dict(Destination.choices)
    events = AuditEvent.objects.filter(entity='Publication', entity_id=str(publication.pk))
    submissions = _submission_events().filter(entity_id=str(publication.pk))
    for event in submissions:
        center = event.metadata.get('center_name')
        if not center and 'center_id' in event.metadata:
            recorded_id = event.metadata['center_id']
            center = f'Centro #{recorded_id}' if recorded_id is not None else 'Sin asignar'
        entries.append((event.created_at, 'Envío a revisión',
                        center or unknown,
                        destinations.get(event.submitted_destination, unknown)))
    if not submissions and publication.submitted_at:
        entries.append((publication.submitted_at, 'Envío a revisión', unknown, unknown))

    for event in events.filter(action='inventory.transfer.completed'):
        center = RecyclingCenter.objects.filter(pk=event.metadata.get('center_id')).first()
        entries.append((event.created_at, 'Transferencia finalizada', center or unknown, ''))
    moderation_centers = {}
    rejected_destinations = {}
    for event in events:
        meta = event.metadata
        if meta.get('decision_id'):
            moderation_centers[meta['decision_id']] = meta.get('center_id')
        if event.action == 'inventory.reception.rejected':
            rejected_destinations[meta.get('inspection_id')] = destinations.get(meta.get('destination'), unknown)
        before = event.before or {}
        if (event.action in ('publication.submitted', 'publication.updated') and
                before.get('status') == Publication.Status.CHANGES_REQUESTED and before.get('destination')):
            after = (event.after or {}).get('destination') or meta.get('destination')
            if after and after != before['destination']:
                change = f"{destinations.get(before['destination'], unknown)} → {destinations.get(after, unknown)}"
                entries.append((event.created_at, 'Cambio de destino', meta.get('center_name') or unknown, change))

    centers = RecyclingCenter.objects.in_bulk({pk for pk in moderation_centers.values() if pk is not None})
    for decision in publication.moderation_decisions.all():
        center_id = moderation_centers.get(decision.pk)
        center = centers.get(center_id) or (f'Centro #{center_id}' if center_id is not None else unknown)
        entries.append((decision.decided_at, decision.get_resulting_status_display(), center, decision.notes))
    for attempt in publication.reception_inspections.select_related('center', 'inventory_item').order_by('pk'):
        label = 'Entrega aceptada' if attempt.decision == 'accepted' else 'Entrega rechazada'
        destination = (attempt.inventory_item.get_receipt_destination_display() if attempt.inventory_item
                       else rejected_destinations.get(attempt.pk, unknown))
        entries.append((attempt.inspected_at, label, attempt.center, ' · '.join(filter(None, [destination, attempt.notes]))))
    if publication.withdrawn_at:
        entries.append((publication.withdrawn_at, 'Retirada', unknown, ''))
    return sorted(entries, key=lambda entry: entry[0], reverse=True)


@login_required
@require_safe
@never_cache
def rae_detail(request, pk):
    publication = get_object_or_404(_publications(request, _centers(request)), pk=pk)
    centers = allowed_reception_centers(request.user)
    item = getattr(publication, 'inventory_object', None)
    can_receive = (publication.status == Publication.Status.APPROVED and
                   (centers.filter(pk=publication.operational_center_id).exists() if item else centers.exists()))
    return render(request, 'backoffice/rae_detail.html', {
        'staff_section': 'rae', 'publication': publication, 'history': _history(publication),
        'reception_label': RaeFilterForm.Reception(publication.reception_state).label,
        'link_moderation': (user_can_moderate(request.user) and publication.submitted_at and
                            publication.status not in (Publication.Status.WITHDRAWN, Publication.Status.DRAFT)),
        'link_reception': can_receive,
    })


@login_required
@require_safe
def rae_photo(request, pk, photo_id):
    authorized = _publications(request, _centers(request)).filter(pk=pk)
    photo = get_object_or_404(PublicationPhoto, pk=photo_id, publication_id__in=authorized.values('pk'))
    return serve_publication_photo(photo)
