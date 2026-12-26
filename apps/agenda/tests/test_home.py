"""Accueil des membres : aujourd'hui d'abord, puis « À faire », puis les sept prochains jours."""

from datetime import date, time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.actors.resolvers import NAME_COOKIE
from apps.actors.services import get_or_create_for_name
from apps.agenda import services
from apps.core.dates import combine
from apps.presences.models import Presence

pytestmark = pytest.mark.django_db

# Un mercredi, 15 h à Paris : la journée a un passé et un avenir.
TODAY = date(2030, 3, 13)
NOW = combine(TODAY, time(15, 0))


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    # `timezone.localdate()` passe par `timezone.now()` : les deux suivent.
    monkeypatch.setattr(timezone, "now", lambda: NOW)


def at(days, hour, minute=0):
    return combine(TODAY + timedelta(days=days), time(hour, minute))


def make(title, start, end, *, name="Nora Diallo", room=None):
    return services.create(
        actor=get_or_create_for_name(name), title=title, start=start, end=end, room=room
    )


def home(client):
    return client.get(reverse("agenda:home")).content.decode()


def test_today_comes_first_with_finished_and_current_events(member_client, room):
    make("Groupe de lecture", at(0, 10), at(0, 12), room=room)
    make("Séance : lire Bourdieu", at(0, 14), at(0, 16), room=room)
    make("Projection", at(0, 18), at(0, 21))
    body = home(member_client)
    today = body.index("Aujourd'hui · mercredi 13 mars")
    assert today < body.index("Groupe de lecture") < body.index("Les sept prochains jours")
    assert body.count("home-today__over") == 1  # la lecture du matin est terminée
    assert body.count('class="home-today__now"') == 1  # la séance a lieu
    assert "terminé" in body


def test_seven_days_grouped_by_day_written_once(member_client):
    make("Réunion", at(1, 10), at(1, 11))
    make("Atelier", at(1, 14), at(1, 16))
    make("Séminaire", at(2, 14), at(2, 16))
    make("Trop loin", at(9, 14), at(9, 16))
    body = home(member_client)
    assert body.count("<h3>Jeudi<span>") == 1  # deux événements, un seul jour écrit
    assert "<h3>Vendredi<span>" in body
    assert "Trop loin" not in body
    assert reverse("agenda:calendar") in body


def test_an_empty_day_points_to_the_next_event(member_client):
    make("Assemblée", at(3, 18), at(3, 20))
    body = home(member_client)
    assert "Rien de prévu aujourd'hui. Prochain rendez-vous" in body
    assert "samedi 16 mars à 18:00" in body


def test_who_is_here_today_by_moment_with_the_public_permanence(member_client):
    for name, period, is_open in [
        ("Nora Diallo", Presence.Period.AFTERNOON, True),
        ("Camille Martin", Presence.Period.AFTERNOON, False),
        ("Yanis Benali", Presence.Period.EVENING, False),
    ]:
        Presence.objects.create(
            actor=get_or_create_for_name(name),
            day=TODAY,
            period=period,
            is_open=is_open,
            start_time=time(14) if is_open else None,
            end_time=time(18) if is_open else None,
            place="Local" if is_open else "",
        )
    Presence.objects.create(
        actor=get_or_create_for_name("Hier"), day=TODAY - timedelta(days=1), period="morning"
    )
    body = home(member_client)
    assert "l&#x27;après-midi, Camille Martin et Nora Diallo ; le soir, Yanis Benali" in body
    assert "permanence publique 14:00 – 18:00, Local" in body
    assert "Hier" not in body


def test_nobody_announced(member_client):
    assert "personne ne l'a annoncé" in home(member_client)


def test_one_invitation_to_give_a_name(member_client):
    body = home(member_client)
    assert "indiquez votre nom ou un pseudo" in body
    assert "Indiquer votre nom" not in body  # pas de second lien dans l'en-tête
    member_client.cookies[NAME_COOKIE] = "Hugo"
    body = home(member_client)
    assert "Bonjour Hugo" in body and "Vous : <strong>Hugo</strong>" in body
    assert "indiquez votre nom" not in body


def test_the_name_page_does_not_link_to_itself(member_client):
    body = member_client.get(reverse("actors:name")).content.decode()
    assert "Indiquer votre nom" not in body


def test_todo_lists_my_missing_report_and_counts_the_others(member_client):
    mine = make("Réunion du groupe", at(-2, 10), at(-2, 12), name="Hugo")
    make("Autre réunion", at(-3, 10), at(-3, 12))
    member_client.cookies[NAME_COOKIE] = "Hugo"
    body = home(member_client)
    assert "À faire" in body
    assert reverse("reports:edit", args=[mine.pk]) in body
    assert "1 autre</a> attend son compte rendu" in body


def test_todo_shows_my_idea_with_a_provisional_date(member_client, make_idea, room):
    idea = make_idea("Atelier : écrire une tribune", name="Hugo")
    services.create_from_idea(idea, start=at(2, 14), end=at(2, 16), room=room)
    member_client.cookies[NAME_COOKIE] = "Hugo"
    body = home(member_client)
    assert "Votre idée" in body and "a une date provisoire : vendredi 15 mars" in body


def test_no_todo_when_nothing_to_do(member_client):
    member_client.cookies[NAME_COOKIE] = "Hugo"
    assert "À faire" not in home(member_client)


def test_cancelled_events_stay_off_the_home(member_client):
    event = make("Annulé", at(1, 10), at(1, 11))
    services.cancel(event, actor=get_or_create_for_name("Nora Diallo"), revision=event.revision)
    assert "Annulé" not in home(member_client)
