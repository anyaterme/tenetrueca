from core.permissions import publication_operational_center
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render

from audit.models import AuditEvent
from backoffice.center_filter import (
    filter_publications_by_admin_centers,
    get_admin_center_filter,
)
from core.permissions import scope_publications, user_can_moderate
from moderation.forms import ModerationDecisionForm, ModerationQueueFilterForm
from moderation.models import ModerationDecision
from moderation.recommendations import decision_proposal
from moderation.services import moderate_publication
from publications.models import Publication, PublicationPhoto
from assistant.services import enqueue_evaluation, evaluation_context
from django.views.decorators.http import require_POST


REVIEWABLE_STATUSES = {
    Publication.Status.PENDING_REVIEW,
    Publication.Status.CHANGES_REQUESTED,
    Publication.Status.APPROVED,
    Publication.Status.REJECTED,
}


def _require_moderator(user):
    if not user_can_moderate(user):
        raise PermissionDenied


def _staff_publications(user):
    publications = (
        Publication.objects.filter(
            submitted_at__isnull=False,
            status__in=REVIEWABLE_STATUSES,
        )
        .select_related(
            'submitter',
            'submitter__habitual_recycling_center', 'routed_center',
            'category',
            'category__parent',
        )
        .prefetch_related(
            Prefetch(
                'photos',
                queryset=PublicationPhoto.objects.order_by(
                    '-is_primary',
                    'sort_order',
                    'created_at',
                ),
                to_attr='staff_photos',
            ),
            Prefetch(
                'moderation_decisions',
                queryset=ModerationDecision.objects.select_related('reviewer').order_by(
                    '-decided_at'
                ),
                to_attr='staff_decisions',
            ),
        )
    )
    return scope_publications(user, publications)


@login_required
def moderation_queue(request):
    _require_moderator(request.user)
    filter_data = request.GET.copy()
    if not filter_data:
        filter_data.update(
            {'status': Publication.Status.PENDING_REVIEW, 'ordering': 'oldest'}
        )
    center_filter = get_admin_center_filter(request)
    filter_form = ModerationQueueFilterForm(
        filter_data,
        user=request.user,
        center_ids=center_filter.center_ids if center_filter.is_active else None,
    )
    publications = filter_publications_by_admin_centers(
        request, _staff_publications(request.user)
    )

    if filter_form.is_valid():
        status = filter_form.cleaned_data['status']
        center = filter_form.cleaned_data['center']
        date_from = filter_form.cleaned_data['date_from']
        date_to = filter_form.cleaned_data['date_to']
        ordering = filter_form.cleaned_data['ordering'] or 'oldest'
        if status:
            publications = publications.filter(status=status)
        if center:
            publications = publications.alias(routing=publication_operational_center()).filter(routing=center.pk)
        if date_from:
            publications = publications.filter(submitted_at__date__gte=date_from)
        if date_to:
            publications = publications.filter(submitted_at__date__lte=date_to)
        publications = publications.order_by(
            '-submitted_at' if ordering == 'newest' else 'submitted_at',
            '-pk' if ordering == 'newest' else 'pk',
        )
    else:
        publications = publications.none()

    paginator = Paginator(publications, settings.MODERATION_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))
    preserved_query = request.GET.copy()
    preserved_query.pop('page', None)
    return render(
        request,
        'moderation/queue.html',
        {
            'filter_form': filter_form,
            'page_obj': page_obj,
            'paginator': paginator,
            'page_range': paginator.get_elided_page_range(page_obj.number),
            'preserved_query': preserved_query.urlencode(),
            'staff_section': 'moderation',
        },
    )


def _review_context(publication, decision_form=None):
    audit_events = AuditEvent.objects.filter(
        entity='Publication',
        entity_id=str(publication.pk),
    ).select_related('actor')[:20]
    ai_context = evaluation_context(publication)
    can_decide = publication.status == Publication.Status.PENDING_REVIEW
    proposal = decision_proposal(ai_context['ai_evaluation']) if can_decide else None
    if decision_form is None:
        decision_form = ModerationDecisionForm(initial={
            'decision': proposal['decision'], 'notes': proposal['notes'],
        } if proposal else None)
    return {
        'publication': publication,
        'decision_form': decision_form,
        'can_decide': can_decide,
        'ai_decision_proposal': proposal,
        'audit_events': audit_events,
        'staff_section': 'moderation',
        **ai_context,
    }


@login_required
def moderation_detail(request, pk):
    _require_moderator(request.user)
    publication = get_object_or_404(_staff_publications(request.user), pk=pk)
    return render(
        request,
        'moderation/detail.html',
        _review_context(publication),
    )


@login_required
def moderation_decide(request, pk):
    _require_moderator(request.user)
    if request.method != 'POST':
        return redirect('moderation:detail', pk=pk)
    publication = get_object_or_404(_staff_publications(request.user), pk=pk)
    form = ModerationDecisionForm(request.POST)
    if form.is_valid():
        try:
            publication, _ = moderate_publication(
                publication_id=publication.pk,
                reviewer=request.user,
                decision=form.cleaned_data['decision'],
                notes=form.cleaned_data['notes'],
            )
        except ValidationError as error:
            form.add_error(None, error.message)
        else:
            messages.success(
                request,
                f'Decisión registrada: {publication.get_status_display()}.',
            )
            return redirect('moderation:detail', pk=publication.pk)
    return render(request, 'moderation/detail.html', _review_context(publication, form))


@login_required
@require_POST
def moderation_reevaluate(request, pk):
    _require_moderator(request.user)
    publication = get_object_or_404(_staff_publications(request.user), pk=pk)
    try:
        _, created = enqueue_evaluation(publication.pk, requested_by=request.user, force=True)
    except ValidationError as error:
        messages.error(request, error.message)
    else:
        messages.success(request, 'Análisis programado.' if created else 'El análisis ya está en curso.')
    return redirect('moderation:detail', pk=pk)
