"""Accueil public : l'affiche du prochain rendez-vous, puis le programme (CLAUDE.md PUB-1)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.actors.services import get_or_create_for_name
from apps.agenda.models import Event
from apps.core.templatetags.typo import insecables
from apps.reports import services as reports

pytestmark = pytest.mark.django_db


def make_event(title, days, *, public=True, status=Event.Status.CONFIRMED):
    start = timezone.now() + timedelta(days=days)
    return Event.objects.create(
        owner=get_or_create_for_name("Nora Diallo"),
        title=title,
        start=start,
        end=start + timedelta(hours=2),
        status=status,
        is_public=public,
    )


def home(client):
    return client.get(reverse("public:home")).content.decode()


def test_next_public_event_is_the_poster_then_the_programme(client, site):
    for days in (2, 4, 6, 8, 10):
        make_event(f"Rendez-vous numéro{days}", days)
    make_event("Pas public", 1, public=False)
    make_event("Provisoire", 1, status=Event.Status.PROVISIONAL)
    make_event("Annulé", 1, status=Event.Status.CANCELLED)
    html = home(client)
    poster, programme = html.split('class="programme"', 1)
    assert "Rendez-vous numéro2" in poster and 'class="affiche' in poster
    for title in ("Rendez-vous numéro4", "Rendez-vous numéro6", "Rendez-vous numéro8"):
        assert title in programme
    assert "Rendez-vous numéro10" not in html  # trois suivants seulement
    assert "5 rendez-vous à venir" in html
    for title in ("Pas public", "Provisoire", "Annulé"):
        assert title not in html
    assert "Nos derniers rendez-vous" not in html


def test_without_upcoming_events_the_last_ones_are_shown(client, site, make_manager):
    reported = make_event("Assemblée générale", -3)
    make_event("Groupe de lecture", -5)
    make_event("Réunion interne", -2, public=False)
    make_event("Annoncé mais pas public", 3, public=False)
    report = reports.save(reported, actor=reported.owner, body="Ce qui a été décidé")
    html = home(client)
    assert "Le prochain programme se prépare" in html
    assert "Assemblée générale" in html and "Groupe de lecture" in html
    assert "Réunion interne" not in html and "Annoncé mais pas public" not in html
    # Le compte rendu n'est signalé qu'une fois publié (PUB-1).
    assert "Lire le compte rendu" not in html
    reports.set_public(report, user=make_manager("manage_public"), is_public=True)
    html = home(client)
    assert html.count("Lire le compte rendu") == 1
    assert reverse("agenda:public_detail", args=[reported.pk]) + "#compte-rendu" in html


def test_long_titles_get_a_smaller_poster(client, site):
    make_event("Conférence-débat : précarité étudiante, réforme des bourses et études", 2)
    assert "affiche affiche--long" in home(client)


def test_french_spaces_become_non_breaking():
    assert insecables("Séminaire : « écrire » !") == "Séminaire\u202f: «\u202fécrire\u202f»\u202f!"
    assert insecables("<b> :") == "<b>\u202f:"  # l'échappement reste au gabarit
    assert insecables("Salle du collectif (Bât. A)") == "Salle du collectif (Bât.\u00a0A)"
