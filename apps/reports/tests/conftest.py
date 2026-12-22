import io
import zipfile
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.actors.services import get_or_create_for_name
from apps.agenda.models import Event


@pytest.fixture
def past_event(db, room):
    now = timezone.now()
    return Event.objects.create(
        owner=get_or_create_for_name("Nora Diallo"),
        title="Réunion du groupe",
        start=now - timedelta(hours=3),
        end=now - timedelta(hours=1),
        room=room,
        status=Event.Status.CONFIRMED,
    )


@pytest.fixture
def future_event(db):
    now = timezone.now()
    return Event.objects.create(
        owner=get_or_create_for_name("Nora Diallo"),
        title="Assemblée à venir",
        start=now + timedelta(days=2),
        end=now + timedelta(days=2, hours=2),
        status=Event.Status.CONFIRMED,
    )


def pdf_file(name="compte-rendu.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4\n% contenu\n%%EOF\n", "application/pdf")


def docx_file(name="notes.docx"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
    return SimpleUploadedFile(name, buffer.getvalue(), "application/octet-stream")


@pytest.fixture
def actor(db):
    return get_or_create_for_name("Léa")
