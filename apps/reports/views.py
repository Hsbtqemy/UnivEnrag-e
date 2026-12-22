"""Comptes rendus : écrire depuis la fiche de l'événement, lire, publier, masquer."""

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.db.models.fields.files import FieldFile
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from apps.actors.resolvers import remember_name
from apps.actors.services import get_or_create_for_name
from apps.agenda.models import Event
from apps.core import ratelimit, uploads
from apps.core.access import public_view
from apps.spaces.models import Space

from . import services
from .forms import HideForm, PublishForm, ReportForm
from .models import EventReport, EventReportVersion

PER_PAGE = 30


def _anchor(event) -> str:
    return reverse("agenda:detail", args=[event.pk]) + "#compte-rendu"


def edit(request, pk):
    """Écrire le compte rendu d'un événement passé, ou le compléter."""
    event = get_object_or_404(Event.objects.select_related("room"), pk=pk)
    report = EventReport.objects.filter(event=event).first()
    reason = services.refusal(event, report)
    if reason:
        messages.error(request, reason)
        return redirect("agenda:detail", pk=pk)

    initial = {"revision": report.revision if report else 0}
    if report:
        initial |= {"body": report.body, "link": report.link}
        last = report.contributions().filter(actor=request.actor).first()
        initial["name_hidden"] = bool(last and last.name_hidden)
    form = ReportForm(
        request.POST or None,
        request.FILES or None,
        initial=initial,
        actor_name=request.actor_name,
        has_attachment=bool(report and report.attachment),
    )
    preview, stale = None, False
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if "apercu" in request.POST:
            preview = data["body"]
        else:
            response = _save(request, event, form)
            if response is not None:
                return response
            stale = form.stale
            report = EventReport.objects.filter(event=event).first()
    return render(
        request,
        "reports/form.html",
        {"event": event, "report": report, "form": form, "preview": preview, "stale": stale},
    )


def _save(request, event, form):
    data = form.cleaned_data
    form.stale = False
    limit, window = settings.REPORT_RATE_LIMIT
    if not ratelimit.hit(request, "report", limit, window):
        return render(request, "429.html", status=429)
    if data["attachment"]:
        limit, window = settings.UPLOAD_RATE_LIMIT
        if not ratelimit.hit(request, "upload", limit, window):
            return render(request, "429.html", status=429)
    try:
        report = services.save(
            event,
            actor=get_or_create_for_name(data["author_name"]),
            user=request.user,
            body=data["body"],
            link=data["link"],
            upload=data["attachment"],
            remove_attachment=data.get("remove_attachment", False),
            name_hidden=data["name_hidden"],
            revision=data["revision"],
        )
    except services.StaleReportError as error:
        form.add_error(None, str(error))
        form.stale = True
        # Le formulaire repart de la version actuelle : un nouvel envoi l'accepte.
        current = EventReport.objects.filter(event=event).first()
        form.data = form.data.copy()
        form.data["revision"] = current.revision if current else 0
        return None
    except services.ReportError as error:
        form.add_error(None, str(error))
        return None
    messages.success(request, "Compte rendu enregistré. Merci !")
    response = redirect(_anchor(report.event))
    remember_name(response, data["author_name"])
    return response


@require_safe
def report_list(request):
    """Tous les comptes rendus, du plus récent au plus ancien, et ceux qui restent à écrire."""
    reports = EventReport.objects.visible().select_related("event", "event__space")
    query = request.GET.get("q", "").strip()
    if query:
        reports = reports.filter(Q(body__icontains=query) | Q(event__title__icontains=query))
    space = Space.objects.filter(slug=request.GET.get("espace", "")).first()
    if space:
        reports = reports.filter(event__space=space)
    page = Paginator(reports.order_by("-event__start"), PER_PAGE).get_page(request.GET.get("page"))
    return render(
        request,
        "reports/list.html",
        {
            "page": page,
            "query": query,
            "space": space,
            "spaces": Space.objects.filter(events__report__isnull=False).distinct(),
            "to_write": services.to_write() if not (query or space) else [],
            "todo_days": settings.REPORT_TODO_DAYS,
        },
    )


def _readable_report(request, pk) -> EventReport:
    report = get_object_or_404(EventReport.objects.select_related("event"), pk=pk)
    # Masqué ou sur un événement masqué : seulement pour qui modère.
    visible = EventReport.objects.visible().filter(pk=pk).exists()
    if not visible and not services.can_moderate(request.user):
        raise Http404
    return report


@require_safe
def attachment(request, pk, version_id=None):
    """Le fichier joint, derrière le code d'accès (CLAUDE.md ESP-2)."""
    report = _readable_report(request, pk)
    if version_id is None:
        field, name = report.attachment, report.attachment_name
    else:
        version = get_object_or_404(report.versions, pk=version_id)
        if not version.attachment:
            raise Http404
        field_def = EventReport._meta.get_field("attachment")
        field, name = FieldFile(report, field_def, version.attachment), version.attachment_name
    if not field:
        raise Http404
    return uploads.serve(field, name)


@require_safe
@public_view
def public_attachment(request, pk):
    report = get_object_or_404(EventReport.objects.public().filter(attachment_public=True), pk=pk)
    if not report.attachment:
        raise Http404
    return uploads.serve(report.attachment, report.attachment_name, public=True)


@require_POST
def publish(request, pk):
    if not services.can_publish(request.user):
        raise PermissionDenied("Droit « Page publique » nécessaire.")
    report = get_object_or_404(EventReport, pk=pk)
    form = PublishForm(request.POST)
    form.is_valid()
    data = form.cleaned_data
    try:
        report = services.set_public(
            report,
            user=request.user,
            is_public=data.get("is_public", False),
            attachment_public=data.get("attachment_public", False),
        )
    except services.ReportError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            "Compte rendu publié sur la fiche publique de l'événement."
            if report.is_public
            else "Le compte rendu n'est plus sur la page publique.",
        )
    return redirect(_anchor(report.event))


@require_POST
def hide(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied("Droit « Modération » nécessaire.")
    report = get_object_or_404(EventReport, pk=pk)
    form = HideForm(request.POST)
    form.is_valid()
    hidden = request.POST.get("hidden") == "1"
    try:
        services.set_hidden(
            report, user=request.user, hidden=hidden, reason=form.cleaned_data.get("reason", "")
        )
    except services.ReportError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Compte rendu masqué." if hidden else "Compte rendu rétabli.")
    # Un compte rendu d'un événement masqué : la fiche n'existe que pour l'agenda.
    return redirect(_anchor(report.event))


@require_POST
def restore(request, pk, version_id):
    if not services.can_restore(request.user):
        raise PermissionDenied("Droit « Agenda » nécessaire.")
    report = get_object_or_404(EventReport, pk=pk)
    version = get_object_or_404(EventReportVersion, pk=version_id, report=report)
    try:
        services.restore(report, version, user=request.user)
    except services.ReportError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Version rétablie.")
    return redirect(_anchor(report.event))
