"""Fichiers envoyés par les membres : contrôles côté serveur et service après contrôle d'accès.

CLAUDE.md ESP-2 : 20 Mo au plus, liste blanche, ni SVG ni HTML, servis par une vue (jamais
par Caddy), en `attachment` sauf les PDF. On ne se fie ni au nom ni au type annoncés par le
navigateur : l'extension choisit le format attendu, puis le début du fichier doit lui
correspondre. Le fichier est rangé sous un nom tiré au hasard ; le nom d'origine n'est
gardé que pour le téléchargement.
"""

import uuid
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.utils import timezone
from django.utils.text import get_valid_filename


@dataclass(frozen=True)
class Format:
    label: str
    content_type: str
    inline: bool  # affiché dans le navigateur (PDF) plutôt que téléchargé


PDF = Format("PDF", "application/pdf", inline=True)
DOC = Format("Word 97-2003", "application/msword", inline=False)
DOCX = Format(
    "Word",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    inline=False,
)
ODT = Format("OpenDocument", "application/vnd.oasis.opendocument.text", inline=False)

# Comptes rendus : des textes (demande du porteur du projet, 22/12/2026 : PDF et Word).
DOCUMENT_FORMATS = {"pdf": PDF, "doc": DOC, "docx": DOCX, "odt": ODT}

OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")  # conteneur des anciens .doc


def extension(name: str) -> str:
    return PurePath(name or "").suffix.lower().lstrip(".")


def _looks_like(ext: str, upload) -> bool:
    upload.seek(0)
    head = upload.read(8)
    upload.seek(0)
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext == "doc":
        return head == OLE_MAGIC
    if ext in ("docx", "odt"):
        if not head.startswith(b"PK\x03\x04"):
            return False
        try:
            with zipfile.ZipFile(upload) as archive:
                names = set(archive.namelist())
                if ext == "docx":
                    return "word/document.xml" in names
                return (
                    "content.xml" in names
                    and archive.read("mimetype").strip() == ODT.content_type.encode()
                )
        except (zipfile.BadZipFile, KeyError, OSError):
            return False
        finally:
            upload.seek(0)
    return False


def validate_document(upload) -> str:
    """Vérifie un fichier envoyé ; renvoie son extension ou lève `ValidationError`."""
    ext = extension(upload.name)
    if ext not in DOCUMENT_FORMATS:
        raise ValidationError("Formats acceptés : PDF, Word (.doc, .docx) ou OpenDocument (.odt).")
    if upload.size > settings.UPLOAD_MAX_BYTES:
        limit = settings.UPLOAD_MAX_BYTES // (1024 * 1024)
        raise ValidationError(f"Le fichier dépasse {limit} Mo.")
    if upload.size == 0:
        raise ValidationError("Le fichier est vide.")
    if not _looks_like(ext, upload):
        raise ValidationError(
            f"Ce fichier ne ressemble pas à un fichier .{ext} : vérifiez qu'il s'ouvre bien, "
            "ou enregistrez-le en PDF."
        )
    return ext


def storage_name(folder: str, original_name: str) -> str:
    """Chemin de rangement : `dossier/AAAA/<hasard>.ext`, sans rien du nom d'origine."""
    return f"{folder}/{timezone.now():%Y}/{uuid.uuid4().hex}.{extension(original_name)}"


def download_name(original_name: str) -> str:
    """Nom proposé au téléchargement : celui d'origine, débarrassé de tout chemin."""
    name = get_valid_filename(PurePath(original_name or "").name) or "document"
    return name[:150]


def serve(field_file, original_name: str, *, public: bool = False) -> FileResponse:
    """Sert un fichier dont l'accès a déjà été vérifié par la vue."""
    ext = extension(field_file.name)
    fmt = DOCUMENT_FORMATS.get(ext)
    if fmt is None:
        raise Http404
    try:
        handle = field_file.open("rb")
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(
        handle,
        as_attachment=not fmt.inline,
        filename=download_name(original_name),
        content_type=fmt.content_type,
    )
    # Derrière le code d'accès : ni cache partagé, ni copie sur un téléphone prêté.
    response["Cache-Control"] = "public, max-age=3600" if public else "private, no-store"
    return response
