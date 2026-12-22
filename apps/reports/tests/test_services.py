"""Comptes rendus : qui écrit, l'historique, la publication, le masquage."""

import pytest

from apps.actors.services import get_or_create_for_name
from apps.agenda import services as agenda_services
from apps.agenda.models import Event
from apps.audit.models import AuditLog
from apps.reports import services
from apps.reports.models import EventReport, EventReportVersion

from .conftest import pdf_file

pytestmark = pytest.mark.django_db


def test_a_member_writes_then_another_completes(past_event, actor):
    report = services.save(past_event, actor=actor, body="On a décidé une permanence.")
    samir = get_or_create_for_name("Samir")
    services.save(past_event, actor=samir, body=report.body + "\n- Tract", revision=report.revision)
    report.refresh_from_db()
    assert report.revision == 2
    assert [a.display_name for a in report.authors()] == ["Léa", "Samir"]
    actions = list(report.versions.order_by("created_at", "id").values_list("action", flat=True))
    assert actions == ["created", "updated"]
    # Un membre n'a pas de compte : rien dans le journal d'activité.
    assert not AuditLog.objects.exists()


def test_a_stale_revision_is_refused(past_event, actor):
    report = services.save(past_event, actor=actor, body="Version 1")
    services.save(past_event, actor=actor, body="Version 2", revision=report.revision)
    with pytest.raises(services.StaleReportError):
        services.save(past_event, actor=actor, body="Écrit sur la version 1", revision=1)
    assert EventReport.objects.get().body == "Version 2"


def test_two_first_versions_at_once_do_not_overwrite(past_event, actor):
    services.save(past_event, actor=actor, body="Premier", revision=0)
    with pytest.raises(services.StaleReportError):
        services.save(past_event, actor=actor, body="Second, sans voir le premier", revision=0)


def test_empty_report_is_refused(past_event, actor):
    with pytest.raises(services.ReportError, match="quelques lignes"):
        services.save(past_event, actor=actor, body="   ")


def test_a_link_or_a_file_alone_is_enough(past_event, actor):
    report = services.save(past_event, actor=actor, upload=pdf_file())
    assert report.attachment.name.startswith("comptes-rendus/")
    assert report.attachment_name == "compte-rendu.pdf"
    # Le nom d'origine n'entre jamais dans le chemin de rangement.
    assert "compte-rendu" not in report.attachment.name.split("/")[-1]


def test_not_before_the_event_nor_for_a_cancelled_one(future_event, past_event, actor):
    with pytest.raises(services.ReportError, match="commencé"):
        services.save(future_event, actor=actor, body="Trop tôt")
    past_event.status = Event.Status.CANCELLED
    past_event.save()
    with pytest.raises(services.ReportError, match="annulé"):
        services.save(past_event, actor=actor, body="Il n'a pas eu lieu")


def test_members_write_even_when_the_agenda_is_closed_to_them(
    members_cannot_edit, past_event, actor
):
    # Décision du porteur du projet (22/12/2026) : comme déposer une idée.
    assert services.save(past_event, actor=actor, body="Texte")


def test_publication_needs_the_right_and_a_public_event(past_event, actor, make_manager):
    report = services.save(past_event, actor=actor, body="Texte")
    agenda_only = make_manager("manage_agenda", username="agenda")
    with pytest.raises(services.ReportError, match="page publique"):
        services.set_public(report, user=agenda_only, is_public=True)
    publisher = make_manager("manage_public", username="public")
    with pytest.raises(services.ReportError, match="Publiez d'abord l'événement"):
        services.set_public(report, user=publisher, is_public=True)
    past_event.is_public = True
    past_event.save()
    report = services.set_public(report, user=publisher, is_public=True)
    assert report.is_public and not report.attachment_public
    assert EventReport.objects.public().get() == report
    assert AuditLog.objects.filter(action="reports.public").count() == 1


def test_hiding_needs_a_reason_and_unpublishes(past_event, actor, make_manager):
    past_event.is_public = True
    past_event.save()
    report = services.save(past_event, actor=actor, body="Texte")
    report = services.set_public(
        report, user=make_manager("manage_public", username="p"), is_public=True
    )
    moderator = make_manager("moderate", username="m")
    with pytest.raises(services.ReportError, match="motif"):
        services.set_hidden(report, user=moderator, hidden=True)
    report = services.set_hidden(report, user=moderator, hidden=True, reason="Noms cités")
    assert report.is_hidden and not report.is_public
    assert not EventReport.objects.visible().exists()
    assert not EventReport.objects.public().exists()
    with pytest.raises(services.ReportError, match="masqué"):
        services.save(past_event, actor=actor, body="Encore", revision=report.revision)
    report = services.set_hidden(report, user=moderator, hidden=False)
    assert EventReport.objects.visible().exists()


def test_restore_brings_back_an_old_version_and_its_file(past_event, actor, make_manager):
    first = services.save(past_event, actor=actor, body="Première", upload=pdf_file())
    old_file = first.attachment.name
    services.save(
        past_event, actor=actor, body="Seconde", remove_attachment=True, revision=first.revision
    )
    version = EventReportVersion.objects.get(action="created")
    with pytest.raises(services.ReportError, match="agenda"):
        services.restore(first, version, user=make_manager("moderate", username="m"))
    report = services.restore(first, version, user=make_manager("manage_agenda", username="a"))
    assert report.body == "Première" and report.attachment.name == old_file
    assert report.versions.first().action == "restored"
    assert AuditLog.objects.filter(action="reports.restored").exists()


def test_public_authors_respect_the_wish_to_stay_unnamed(past_event, actor):
    report = services.save(past_event, actor=actor, body="A", name_hidden=True)
    samir = get_or_create_for_name("Samir")
    services.save(past_event, actor=samir, body="A\nB", revision=report.revision)
    assert [a.display_name for a in report.authors()] == ["Léa", "Samir"]
    assert [a.display_name for a in report.authors(public=True)] == ["Samir"]


def test_an_event_with_a_report_cannot_be_deleted(past_event, actor, make_manager):
    services.save(past_event, actor=actor, body="Texte")
    with pytest.raises(agenda_services.EventError, match="compte rendu"):
        agenda_services.delete(past_event, user=make_manager("manage_agenda"))
    assert Event.all_objects.filter(pk=past_event.pk).exists()


def test_to_write_lists_recent_past_events_without_report(past_event, future_event, actor):
    assert list(services.to_write()) == [past_event]
    services.save(past_event, actor=actor, body="Fait")
    assert list(services.to_write()) == []


def test_anonymizing_a_person_covers_their_reports(past_event, actor):
    from apps.actors.services import anonymize

    report = services.save(past_event, actor=actor, body="Texte")
    anonymize(actor)
    assert [a.display_name for a in report.authors()] == ["Anonyme"]
