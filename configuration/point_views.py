from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from configuration.models import FunctionalRule
from configuration.permissions import MANAGE_POINTS, VIEW_POINTS, configuration_feature
from configuration.point_rules import RULES, StalePointRule, active_versions, change_amount, current_version
from points.services import MOVEMENT_RULES


class AmountForm(forms.Form):
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    value = forms.IntegerField(label=_('Nuevo importe'), min_value=1, max_value=32767)
    reason = forms.CharField(label=_('Motivo de la modificación'), max_length=2000,
                             widget=forms.Textarea(attrs={'rows': 3}))


def rule_for(key):
    if key not in RULES:
        raise Http404
    return RULES[key]


def rule_context(rule, current=None):
    reason = next(reason for reason, definition in MOVEMENT_RULES.items() if definition == rule)
    return {'rule': rule, 'reason': reason, 'current': current or current_version(rule),
            'staff_section': 'configuration', 'configuration_section': 'points'}


@never_cache
@configuration_feature(VIEW_POINTS)
@require_GET
def overview(request):
    from configuration.point_content import editorial_warnings
    versions = active_versions(RULES.values())
    rows = [rule_context(rule, versions[rule.key]) for rule in RULES.values()]
    return render(request, 'configuration/point_rules.html', {
        'rows': rows, 'staff_section': 'configuration', 'configuration_section': 'points',
        'warnings': editorial_warnings(rows),
    })


@never_cache
@configuration_feature(VIEW_POINTS)
@require_GET
def history(request, key):
    rule = rule_for(key)
    context = rule_context(rule)
    versions = list(FunctionalRule.objects.filter(key=key).select_related('changed_by').order_by('version'))
    previous = None
    for version in versions:
        version.previous = previous
        previous = version.value
    return render(request, 'configuration/point_history.html', {**context, 'versions': reversed(versions)})


@never_cache
@configuration_feature(MANAGE_POINTS)
@require_http_methods(['GET', 'POST'])
def edit(request, key):
    rule = rule_for(key)
    context = rule_context(rule)
    form = AmountForm(request.POST if request.method == 'POST' else None, initial={
        'version': context['current'].version, 'value': context['current'].value})
    status = 200
    if request.method == 'POST' and form.is_valid():
        try:
            new = change_amount(rule, expected_version=form.cleaned_data['version'], value=form.cleaned_data['value'],
                                reason=form.cleaned_data['reason'], actor=request.user)
        except StalePointRule as error:
            form.add_error(None, error)
            context = rule_context(rule)
            status = 409
        except ValidationError as error:
            form.add_error(None, error)
            status = 400
        else:
            messages.success(request, _('Sin cambios de importe.') if new.version == form.cleaned_data['version']
                             else _('Regla de puntos actualizada.'))
            return redirect('configuration:point_rules')
    elif request.method == 'POST':
        status = 400
    return render(request, 'configuration/point_edit.html', {**context, 'form': form}, status=status)
