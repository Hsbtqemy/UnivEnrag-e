"""Comptes rendus d'événements (CDC §5 « Comptes rendus », décision du porteur du projet du
22/12/2026 : écrits par les membres, publiés par un habilité).

Un seul compte rendu par événement, que chacun complète sous son nom. Chaque enregistrement
garde une version complète (`EventReportVersion`, en ajout seul) : c'est l'historique, la
liste des auteurs et la source d'une restauration. Rien ne se supprime : on masque avec un
motif (CLAUDE.md MOD-1).
"""

import html
import re

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.text import Truncator

from apps.agenda.models import Event
from apps.core.markdown import render as render_markdown
from apps.core.uploads import DOCUMENT_FORMATS, extension

# Statuts d'un événement qui peut recevoir un compte rendu : il a (sans doute) eu lieu.
REPORTABLE_STATUSES = (Event.Status.CONFIRMED, Event.Status.PROVISIONAL)


def attachment_path(instance, filename):
    from apps.core.uploads import storage_name

    return storage_name("comptes-rendus", filename)


class EventReportQuerySet(models.QuerySet):
    def visible(self):
        """Ce que lisent les membres : pas masqué, sur un événement qui existe encore."""
        return self.filter(is_hidden=False, event__in=Event.objects.all())

    def public(self):
        """Seul point d'entrée des vues publiques (CLAUDE.md PUB-1) : publié par un habilité,
        pas masqué, et son événement est lui-même public."""
        return self.filter(is_public=True, is_hidden=False, event__in=Event.objects.public())


class EventReport(models.Model):
    # PROTECT : un événement qui a un compte rendu ne se supprime plus, il se masque.
    event = models.OneToOneField(
        "agenda.Event", on_delete=models.PROTECT, related_name="report", verbose_name="événement"
    )
    body = models.TextField("texte", blank=True)
    link = models.URLField("lien vers des notes ailleurs", max_length=500, blank=True)
    attachment = models.FileField("fichier", upload_to=attachment_path, blank=True, max_length=200)
    attachment_name = models.CharField("nom du fichier", max_length=200, blank=True)
    # Publication : décidée par un habilité « page publique », jamais par défaut (PUB-1).
    is_public = models.BooleanField("publié", default=False)
    # Le fichier et le lien restent internes tant qu'on ne les publie pas aussi : un pad est
    # souvent modifiable par qui a son adresse.
    attachment_public = models.BooleanField("fichier et lien publiés aussi", default=False)
    # Modération (CLAUDE.md MOD-1) : le motif s'affiche à la place du contenu.
    is_hidden = models.BooleanField("masqué", default=False)
    hidden_reason = models.CharField("motif du masquage", max_length=300, blank=True)
    # Verrouillage optimiste : deux personnes qui complètent en même temps ne s'écrasent pas.
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EventReportQuerySet.as_manager()

    class Meta:
        verbose_name = "compte rendu"
        verbose_name_plural = "comptes rendus"
        ordering = ["-event__start"]

    def __str__(self) -> str:
        return f"Compte rendu · {self.event}"

    @property
    def attachment_format(self):
        return DOCUMENT_FORMATS.get(extension(self.attachment.name)) if self.attachment else None

    @property
    def excerpt(self) -> str:
        """Le début du texte, sans mise en forme : pour la liste des comptes rendus."""
        text = strip_tags(re.sub(r"</(p|li)>", " ", str(render_markdown(self.body))))
        return Truncator(" ".join(html.unescape(text).split())).words(30)

    @property
    def has_content(self) -> bool:
        return bool(self.body.strip() or self.link or self.attachment)

    def contributions(self):
        return self.versions.filter(action__in=EventReportVersion.CONTENT_ACTIONS)

    def authors(self, *, public: bool = False) -> list:
        """Personnes qui ont écrit ou complété, dans l'ordre de leur première contribution.

        Sur la page publique, une personne n'apparaît pas si sa dernière contribution
        demandait de taire son nom.
        """
        seen, hidden = {}, {}
        for version in self.contributions().select_related("actor").order_by("created_at", "id"):
            if version.actor_id is None:
                continue
            seen.setdefault(version.actor_id, version.actor)
            hidden[version.actor_id] = version.name_hidden
        return [a for pk, a in seen.items() if not (public and hidden[pk])]


class EventReportVersion(models.Model):
    """Une version complète du compte rendu, en ajout seul (CLAUDE.md AGE-4, transposé)."""

    class Action(models.TextChoices):
        CREATED = "created", "Écrit"
        UPDATED = "updated", "Complété"
        RESTORED = "restored", "Version précédente rétablie"
        PUBLISHED = "published", "Publié"
        UNPUBLISHED = "unpublished", "Retiré de la page publique"
        HIDDEN = "hidden", "Masqué"
        SHOWN = "shown", "Rétabli après masquage"

    CONTENT_ACTIONS = (Action.CREATED, Action.UPDATED)

    report = models.ForeignKey(EventReport, on_delete=models.CASCADE, related_name="versions")
    action = models.CharField(max_length=12, choices=Action.choices)
    actor = models.ForeignKey(
        "actors.Actor", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    body = models.TextField(blank=True)
    link = models.URLField(max_length=500, blank=True)
    # Le fichier de cette version : un nouveau fichier n'efface jamais l'ancien.
    attachment = models.CharField(max_length=200, blank=True)
    attachment_name = models.CharField(max_length=200, blank=True)
    name_hidden = models.BooleanField("nom tu sur la page publique", default=False)
    note = models.CharField(max_length=300, blank=True)  # motif d'un masquage
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "version de compte rendu"
        verbose_name_plural = "historique des comptes rendus"
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.get_action_display()} · {self.report}"

    @property
    def author_label(self) -> str:
        if self.actor_id:
            return self.actor.display_name
        if self.user_id:
            return f"{self.user} (gestion)"
        return "Le site"
