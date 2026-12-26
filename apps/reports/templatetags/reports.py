"""Le compte rendu sur la fiche d'un événement, interne ou publique.

Une balise plutôt qu'un appel depuis les vues de l'agenda : l'agenda ne dépend pas des
comptes rendus (sens des dépendances, CLAUDE.md « Architecture »).
"""

from django import template

from apps.core.markdown import render as render_markdown

from .. import services
from ..forms import PublishForm
from ..models import EventReport

register = template.Library()


@register.inclusion_tag("reports/_event_section.html", takes_context=True)
def event_report(context, event):
    request = context["request"]
    report = EventReport.objects.filter(event=event).first()
    moderator = services.can_moderate(request.user)
    versions = []
    if report is not None:
        versions = list(report.versions.select_related("actor", "user")[:50])
    return {
        "request": request,
        "csrf_token": context.get("csrf_token"),
        "event": event,
        "report": report,
        "body_html": render_markdown(report.body) if report else "",
        "authors": report.authors() if report else [],
        "versions": versions,
        "reportable": services.reportable(event),
        "can_write": not services.refusal(event, report),
        "can_publish": services.can_publish(request.user),
        "can_moderate": moderator,
        "can_restore": services.can_restore(request.user),
        "event_is_public": event.status == event.Status.CONFIRMED and event.is_public,
        "publish_form": PublishForm(
            initial={
                "is_public": report.is_public,
                "attachment_public": report.attachment_public,
            }
        )
        if report
        else None,
    }


@register.inclusion_tag("reports/_public_section.html")
def public_event_report(event):
    # Seul point d'entrée public : `EventReport.objects.public()` (CLAUDE.md PUB-1).
    report = EventReport.objects.public().filter(event=event).first()
    return {
        "report": report,
        "body_html": render_markdown(report.body) if report else "",
        "authors": report.authors(public=True) if report else [],
    }


@register.simple_tag
def reports_to_write(actor):
    """Pour « À faire » sur l'accueil des membres : les comptes rendus qui manquent aux
    événements que porte `actor`, et combien d'autres en attendent un (décision 29 : tout
    membre peut les écrire)."""
    events = list(services.to_write().select_related("owner"))
    mine = [e for e in events if actor is not None and e.owner_id == actor.pk]
    return {"mine": mine[:3], "others": len(events) - len(mine[:3])}
