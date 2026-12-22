"""Comptes rendus vus par les membres, la gestion et le public."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.reports import services
from apps.reports.models import EventReport
from conftest import login_verified

from .conftest import docx_file, pdf_file

pytestmark = pytest.mark.django_db


def _post(client, event, **data):
    payload = {"body": "", "link": "", "author_name": "Léa", "revision": 0} | data
    return client.post(reverse("reports:edit", args=[event.pk]), payload)


def test_member_writes_from_the_event_page(member_client, past_event):
    page = member_client.get(reverse("agenda:detail", args=[past_event.pk]))
    assert "Écrire le compte rendu" in page.content.decode()
    response = _post(member_client, past_event, body="**Décidé** : une permanence.")
    assert response.status_code == 302
    assert response["Location"].endswith("#compte-rendu")
    page = member_client.get(response["Location"]).content.decode()
    assert "<strong>Décidé</strong>" in page and "Léa" in page
    assert "réservé aux membres" in page


def test_no_write_button_before_the_event(member_client, future_event):
    page = member_client.get(reverse("agenda:detail", args=[future_event.pk])).content.decode()
    assert "Écrire le compte rendu" not in page
    response = member_client.get(reverse("reports:edit", args=[future_event.pk]))
    assert response.status_code == 302


def test_preview_does_not_save(member_client, past_event):
    response = _post(member_client, past_event, body="*Brouillon*", apercu="1")
    assert response.status_code == 200
    assert "<em>Brouillon</em>" in response.content.decode()
    assert not EventReport.objects.exists()


def test_concurrent_edit_keeps_the_text(member_client, past_event, actor):
    services.save(past_event, actor=actor, body="Écrit par quelqu'un d'autre")
    response = _post(member_client, past_event, body="Mon texte à moi", revision=0)
    assert response.status_code == 200
    html = response.content.decode()
    assert "Mon texte à moi" in html and "Écrit par quelqu" in html
    assert "pendant que vous écriviez" in html
    # Le formulaire repart de la version actuelle : renvoyer suffit.
    assert 'name="revision" value="1"' in html


def test_upload_pdf_then_download_behind_the_access_code(member_client, past_event):
    response = _post(member_client, past_event, attachment=pdf_file())
    assert response.status_code == 302
    report = EventReport.objects.get()
    url = reverse("reports:attachment", args=[report.pk])
    download = member_client.get(url)
    assert download.status_code == 200
    assert download["Content-Type"] == "application/pdf"
    assert download["Cache-Control"] == "private, no-store"
    assert b"".join(download.streaming_content).startswith(b"%PDF-")
    # Sans le code d'accès : renvoyé vers la saisie du code.
    assert Client().get(url).status_code == 302


def test_word_file_is_downloaded_not_displayed(member_client, past_event):
    _post(member_client, past_event, attachment=docx_file())
    report = EventReport.objects.get()
    download = member_client.get(reverse("reports:attachment", args=[report.pk]))
    assert download["Content-Disposition"].startswith('attachment; filename="notes.docx"')


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("faux.pdf", b"<html><script>alert(1)</script></html>"),
        ("image.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
        ("page.html", b"<html></html>"),
        ("faux.docx", b"PK\x03\x04pas vraiment un zip"),
        ("ancien.doc", b"%PDF-1.4 mais pas un doc"),
    ],
)
def test_suspicious_files_are_refused(member_client, past_event, name, content):
    upload = SimpleUploadedFile(name, content, "application/pdf")
    response = _post(member_client, past_event, body="Texte", attachment=upload)
    assert response.status_code == 200
    assert not EventReport.objects.exists()


def test_files_over_the_limit_are_refused(member_client, past_event, settings):
    settings.UPLOAD_MAX_BYTES = 10
    response = _post(member_client, past_event, attachment=pdf_file())
    assert "dépasse" in response.content.decode()


def test_hidden_report_and_its_file_are_withdrawn(member_client, past_event, actor, make_manager):
    report = services.save(past_event, actor=actor, body="Texte gênant", upload=pdf_file())
    services.set_hidden(
        report, user=make_manager("moderate"), hidden=True, reason="Noms cités sans accord"
    )
    page = member_client.get(reverse("agenda:detail", args=[past_event.pk])).content.decode()
    assert "Texte gênant" not in page and "Noms cités sans accord" in page
    assert member_client.get(reverse("reports:attachment", args=[report.pk])).status_code == 404
    assert "Texte gênant" not in member_client.get(reverse("reports:list")).content.decode()


def test_list_shows_reports_and_those_to_write(member_client, past_event, actor):
    page = member_client.get(reverse("reports:list")).content.decode()
    assert "À écrire" in page and "Réunion du groupe" in page
    services.save(past_event, actor=actor, body="Une permanence le jeudi")
    page = member_client.get(reverse("reports:list")).content.decode()
    assert "À écrire" not in page and "Une permanence le jeudi" in page
    found = member_client.get(reverse("reports:list"), {"q": "jeudi"}).content.decode()
    assert "Réunion du groupe" in found
    missing = member_client.get(reverse("reports:list"), {"q": "introuvable"}).content.decode()
    assert "Aucun compte rendu ne correspond" in missing


def test_nothing_public_before_publication(client, site, past_event, actor, make_manager):
    """CLAUDE.md PUB-1 : ni le texte, ni le lien, ni le fichier avant une décision."""
    past_event.is_public = True
    past_event.save()
    report = services.save(
        past_event,
        actor=actor,
        body="Le texte du compte rendu",
        link="https://pad.example/notes",
        upload=pdf_file(),
    )
    public_url = reverse("agenda:public_detail", args=[past_event.pk])
    file_url = reverse("reports:public_attachment", args=[report.pk])
    assert "Le texte du compte rendu" not in client.get(public_url).content.decode()
    assert client.get(file_url).status_code == 404

    publisher = make_manager("manage_public")
    services.set_public(report, user=publisher, is_public=True)
    html = client.get(public_url).content.decode()
    assert "Le texte du compte rendu" in html and "Léa" in html
    assert "pad.example" not in html and file_url not in html
    assert client.get(file_url).status_code == 404

    services.set_public(report, user=publisher, is_public=True, attachment_public=True)
    html = client.get(public_url).content.decode()
    assert "pad.example" in html and file_url in html
    assert client.get(file_url).status_code == 200


def test_unnamed_author_stays_unnamed_in_public(client, site, past_event, actor, make_manager):
    past_event.is_public = True
    past_event.save()
    report = services.save(past_event, actor=actor, body="Texte", name_hidden=True)
    services.set_public(report, user=make_manager("manage_public"), is_public=True)
    html = client.get(reverse("agenda:public_detail", args=[past_event.pk])).content.decode()
    assert "Texte" in html and "Léa" not in html


def test_publish_and_hide_views_check_rights(member_client, past_event, actor, make_manager):
    report = services.save(past_event, actor=actor, body="Texte")
    publish = reverse("reports:publish", args=[report.pk])
    hide = reverse("reports:hide", args=[report.pk])
    # Un membre sans compte : refusé (redirigé ou 403, jamais exécuté).
    assert member_client.post(publish, {"is_public": "on"}).status_code in (302, 403)
    assert member_client.post(hide, {"hidden": "1", "reason": "x"}).status_code in (302, 403)
    report.refresh_from_db()
    assert not report.is_public and not report.is_hidden

    moderator = login_verified(Client(), make_manager("moderate"))
    response = moderator.post(hide, {"hidden": "1", "reason": "Hors sujet"})
    assert response.status_code == 302
    report.refresh_from_db()
    assert report.is_hidden and report.hidden_reason == "Hors sujet"


def test_restore_from_the_event_page(admin_client, past_event, actor):
    first = services.save(past_event, actor=actor, body="Première version")
    services.save(past_event, actor=actor, body="Seconde", revision=first.revision)
    version = first.versions.get(action="created")
    page = admin_client.get(reverse("agenda:detail", args=[past_event.pk])).content.decode()
    assert "Revenir à cette version" in page
    admin_client.post(reverse("reports:restore", args=[first.pk, version.pk]))
    first.refresh_from_db()
    assert first.body == "Première version"
