"""Écritures sur les comptes rendus. Toute modification passe par ici et laisse une version.

Écrire et compléter : tout membre, sous son nom, quel que soit le réglage « Les membres
modifient l'agenda » (décision du porteur du projet, 22/12/2026 : écrire un compte rendu
ressemble à déposer une idée). Publier : habilité « page publique ». Masquer : habilité
« modération ». Rétablir une version : habilité « agenda ».
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.capabilities import has_capability
from apps.agenda.models import Event
from apps.audit import audit

from .models import REPORTABLE_STATUSES, EventReport, EventReportVersion

Action = EventReportVersion.Action


class ReportError(Exception):
    """Opération refusée ; le message s'affiche tel quel."""


class StaleReportError(ReportError):
    def __init__(self):
        super().__init__(
            "Quelqu'un a modifié ce compte rendu pendant que vous écriviez. Votre texte est "
            "gardé ci-dessous ; reprenez ce que l'autre personne a ajouté (affiché plus bas), "
            "puis enregistrez."
        )


def can_publish(user) -> bool:
    return has_capability(user, "manage_public")


def can_moderate(user) -> bool:
    return has_capability(user, "moderate")


def can_restore(user) -> bool:
    # DÉCISION (à confirmer) : l'habilité « agenda », comme pour l'historique d'un événement.
    return has_capability(user, "manage_agenda")


def reportable(event: Event, now=None) -> bool:
    """Un compte rendu s'écrit une fois l'événement commencé, s'il a (sans doute) eu lieu."""
    return event.status in REPORTABLE_STATUSES and event.start <= (now or timezone.now())


def refusal(event: Event, report: EventReport | None) -> str:
    """Pourquoi on ne peut pas écrire, ou une chaîne vide."""
    if report is not None and report.is_hidden:
        return "Ce compte rendu est masqué : il ne se modifie plus."
    if event.status not in REPORTABLE_STATUSES:
        return "Un événement annulé, masqué ou à reprogrammer n'a pas de compte rendu."
    if event.start > timezone.now():
        return "Le compte rendu s'écrit une fois l'événement commencé."
    return ""


def to_write(now=None):
    """Événements passés depuis moins de `REPORT_TODO_DAYS` jours, sans compte rendu."""
    now = now or timezone.now()
    return (
        Event.objects.filter(
            status__in=REPORTABLE_STATUSES,
            end__lte=now,
            end__gte=now - timedelta(days=settings.REPORT_TODO_DAYS),
            report__isnull=True,
        )
        .select_related("room", "space")
        .order_by("-start")
    )


def _snapshot_version(report, action, *, actor=None, user=None, name_hidden=False, note=""):
    return EventReportVersion.objects.create(
        report=report,
        action=action,
        actor=actor,
        user=user if user is not None and user.is_authenticated else None,
        body=report.body,
        link=report.link,
        attachment=report.attachment.name if report.attachment else "",
        attachment_name=report.attachment_name,
        name_hidden=name_hidden,
        note=note,
    )


@transaction.atomic
def save(
    event: Event,
    *,
    actor,
    user=None,
    body: str = "",
    link: str = "",
    upload=None,
    remove_attachment: bool = False,
    name_hidden: bool = False,
    revision: int | None = None,
) -> EventReport:
    """Écrit le compte rendu de `event`, ou le complète. `upload` a déjà été contrôlé par le
    formulaire (`core.uploads.validate_document`)."""
    if actor is None:
        raise ReportError("Indiquez votre nom pour écrire un compte rendu.")
    event = Event.objects.select_for_update().get(pk=event.pk)
    report = EventReport.objects.select_for_update().filter(event=event).first()
    reason = refusal(event, report)
    if reason:
        raise ReportError(reason)
    creating = report is None
    if creating:
        # Deux premières versions envoyées en même temps : la seconde devient un ajout,
        # mais elle a été écrite sans voir la première.
        if revision:
            raise StaleReportError()
        report = EventReport(event=event)
    elif revision is not None and revision != report.revision:
        raise StaleReportError()

    report.body = body.strip()
    report.link = link.strip()
    if upload is not None:
        # L'ancien fichier reste sur le disque : une version précédente y renvoie.
        report.attachment.save(upload.name, upload, save=False)
        report.attachment_name = upload.name[:200]
    elif remove_attachment:
        report.attachment, report.attachment_name = "", ""
    if not report.has_content:
        raise ReportError("Écrivez quelques lignes, ou donnez un lien ou un fichier.")
    if not creating:
        report.revision += 1
    report.save()
    _snapshot_version(
        report,
        Action.CREATED if creating else Action.UPDATED,
        actor=actor,
        user=user,
        name_hidden=name_hidden,
    )
    audit.log(user, "reports.written" if creating else "reports.updated", report)
    return report


@transaction.atomic
def set_public(report: EventReport, *, user, is_public: bool, attachment_public: bool = False):
    if not can_publish(user):
        raise ReportError("Seule une personne habilitée « page publique » publie un compte rendu.")
    report = EventReport.objects.select_for_update().select_related("event").get(pk=report.pk)
    if is_public:
        if report.is_hidden:
            raise ReportError("Un compte rendu masqué ne se publie pas.")
        if not Event.objects.public().filter(pk=report.event_id).exists():
            raise ReportError(
                "Publiez d'abord l'événement sur l'agenda public : un compte rendu ne sort pas "
                "sans son événement."
            )
    changed = (report.is_public, report.attachment_public) != (is_public, attachment_public)
    report.is_public = is_public
    report.attachment_public = is_public and attachment_public
    report.save(update_fields=["is_public", "attachment_public", "updated_at"])
    if changed:
        _snapshot_version(report, Action.PUBLISHED if is_public else Action.UNPUBLISHED, user=user)
        audit.log(
            user,
            "reports.public",
            report,
            is_public=is_public,
            attachment_public=report.attachment_public,
        )
    return report


@transaction.atomic
def set_hidden(report: EventReport, *, user, hidden: bool, reason: str = "") -> EventReport:
    """Masque ou rétablit (CLAUDE.md MOD-1). Masquer retire aussi de la page publique."""
    if not can_moderate(user):
        raise ReportError("Seule une personne habilitée « modération » masque un compte rendu.")
    report = EventReport.objects.select_for_update().get(pk=report.pk)
    reason = reason.strip()
    if hidden and not reason:
        raise ReportError("Indiquez le motif : il s'affiche à la place du compte rendu.")
    if report.is_hidden == hidden:
        return report
    report.is_hidden = hidden
    report.hidden_reason = reason if hidden else ""
    if hidden:
        report.is_public = report.attachment_public = False
    report.save()
    _snapshot_version(report, Action.HIDDEN if hidden else Action.SHOWN, user=user, note=reason)
    audit.log(user, "reports.hidden" if hidden else "reports.shown", report, reason=reason)
    return report


@transaction.atomic
def restore(report: EventReport, version: EventReportVersion, *, user) -> EventReport:
    """Remet le contenu d'une version ; la restauration est elle-même une nouvelle version."""
    if not can_restore(user):
        raise ReportError("Seule une personne habilitée « agenda » rétablit une version.")
    report = EventReport.objects.select_for_update().get(pk=report.pk)
    if version.report_id != report.pk:
        raise ReportError("Cette version appartient à un autre compte rendu.")
    if report.is_hidden:
        raise ReportError("Rétablissez d'abord le compte rendu masqué.")
    report.body, report.link = version.body, version.link
    report.attachment.name = version.attachment or ""
    report.attachment_name = version.attachment_name
    report.revision += 1
    report.save()
    _snapshot_version(
        report, Action.RESTORED, user=user, note=f"retour à la version n° {version.pk}"
    )
    audit.log(user, "reports.restored", report, version=version.pk)
    return report
