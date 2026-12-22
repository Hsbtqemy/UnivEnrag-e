"""Sauvegarde et restauration de la base (CLAUDE.md « Sécurité et RGPD »).

Une sauvegarde est une archive `sauvegarde-AAAAMMJJ-HHMMSS.tar.gz` qui contient :
  db.sqlite3      copie cohérente faite par l'API de sauvegarde de SQLite (jamais un `cp`
                  sur une base en WAL, qui peut donner une copie corrompue) ;
  manifest.json   date, empreinte SHA-256 de la base, migrations appliquées, fichiers ;
  fichiers/       les fichiers envoyés par les membres (comptes rendus), tels quels.

La restauration vérifie l'empreinte et l'intégrité, refuse une base plus récente que le
code, fait d'abord une sauvegarde de l'état courant, puis remplace la base en place.
"""

import hashlib
import json
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

PREFIX = "sauvegarde-"
SUFFIX = ".tar.gz"
DB_NAME = "db.sqlite3"
MANIFEST_NAME = "manifest.json"
FILES_DIR = "fichiers"


class BackupError(Exception):
    """Sauvegarde inutilisable ; le message s'affiche tel quel."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_integrity(path: Path) -> None:
    with sqlite3.connect(path) as db:
        result = db.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise BackupError(f"Base endommagée : {result}")


def _live_connection() -> sqlite3.Connection:
    connection.ensure_connection()
    return connection.connection


def _applied_migrations() -> list[str]:
    applied = MigrationRecorder(connection).applied_migrations()
    return sorted(f"{app}.{name}" for app, name in applied)


def _media_files() -> list[tuple[Path, str]]:
    """Fichiers envoyés, avec leur chemin relatif dans `MEDIA_ROOT`."""
    root = Path(settings.MEDIA_ROOT)
    if not root.is_dir():
        return []
    return sorted(
        (path, path.relative_to(root).as_posix()) for path in root.rglob("*") if path.is_file()
    )


def create(directory: Path | None = None, *, label: str = "") -> Path:
    """Écrit une archive dans `directory` (par défaut `settings.BACKUP_DIR`)."""
    directory = Path(directory or settings.BACKUP_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    now = timezone.now()
    name = f"{PREFIX}{timezone.localtime(now):%Y%m%d-%H%M%S}{f'-{label}' if label else ''}"
    target = directory / f"{name}{SUFFIX}"
    media = _media_files()
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / DB_NAME
        with sqlite3.connect(db_copy) as destination:
            _live_connection().backup(destination)
        destination.close()
        _check_integrity(db_copy)
        manifest = {
            "created_at": now.isoformat(),
            "sha256": _sha256(db_copy),
            "migrations": _applied_migrations(),
            "files": {name: _sha256(path) for path, name in media},
        }
        (Path(tmp) / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2))
        # Écrite à côté puis renommée : une archive à moitié écrite ne passe jamais
        # pour une sauvegarde.
        partial = target.with_name(target.name + ".part")
        with tarfile.open(partial, "w:gz") as archive:
            archive.add(db_copy, arcname=DB_NAME)
            archive.add(Path(tmp) / MANIFEST_NAME, arcname=MANIFEST_NAME)
            for path, name in media:
                archive.add(path, arcname=f"{FILES_DIR}/{name}")
        partial.rename(target)
    return target


def rotate(directory: Path | None = None, *, keep_days: int | None = None) -> int:
    """Efface les archives de plus de `keep_days` jours ; renvoie le nombre effacé."""
    directory = Path(directory or settings.BACKUP_DIR)
    keep_days = settings.BACKUP_KEEP_DAYS if keep_days is None else keep_days
    limit = (timezone.now() - timedelta(days=keep_days)).timestamp()
    removed = 0
    for archive in directory.glob(f"{PREFIX}*{SUFFIX}"):
        if archive.stat().st_mtime < limit:
            archive.unlink()
            removed += 1
    return removed


def _extract(archive: Path, into: Path) -> dict:
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            names = {m.name for m in members}
            files = [m for m in members if m.name.startswith(f"{FILES_DIR}/")]
            if not {DB_NAME, MANIFEST_NAME} <= names or any(
                m.name not in (DB_NAME, MANIFEST_NAME, FILES_DIR) and m not in files
                for m in members
            ):
                raise BackupError("Cette archive n'est pas une sauvegarde du site.")
            # `filter="data"` refuse les liens, les chemins absolus et les « .. ».
            tar.extractall(into, filter="data")
    except (tarfile.TarError, OSError) as error:
        raise BackupError(f"Archive illisible : {error}") from error
    manifest = json.loads((into / MANIFEST_NAME).read_text())
    if _sha256(into / DB_NAME) != manifest.get("sha256"):
        raise BackupError("L'empreinte ne correspond pas : la base a été modifiée ou abîmée.")
    _check_integrity(into / DB_NAME)
    # Les sauvegardes d'avant les fichiers joints n'ont pas de clé « files ».
    for name, digest in manifest.get("files", {}).items():
        path = into / FILES_DIR / name
        if not path.is_file() or _sha256(path) != digest:
            raise BackupError(f"Fichier manquant ou abîmé dans l'archive : {name}.")
    return manifest


def check(archive: Path) -> dict:
    """Vérifie une archive sans rien toucher ; renvoie son manifeste."""
    with tempfile.TemporaryDirectory() as tmp:
        return _extract(Path(archive), Path(tmp))


def restore(archive: Path) -> tuple[dict, Path]:
    """Remplace la base par celle de l'archive. Renvoie le manifeste et la sauvegarde de
    sécurité faite juste avant. Lancer ensuite `migrate` si l'archive est plus ancienne."""
    with tempfile.TemporaryDirectory() as tmp:
        manifest = _extract(Path(archive), Path(tmp))
        known = MigrationLoader(None, ignore_no_migrations=True).disk_migrations
        unknown = [m for m in manifest["migrations"] if tuple(m.split(".", 1)) not in known]
        if unknown:
            raise BackupError(
                "Cette sauvegarde vient d'une version plus récente du site "
                f"({', '.join(unknown[:3])}…) : déployez d'abord cette version."
            )
        safety = create(label="avant-restauration")
        with sqlite3.connect(Path(tmp) / DB_NAME) as source:
            source.backup(_live_connection())
        source.close()
        _restore_files(Path(tmp) / FILES_DIR, manifest.get("files", {}))
    return manifest, safety


def _restore_files(source: Path, names) -> None:
    """Remet les fichiers de l'archive. Ceux déjà présents restent : un fichier envoyé ne
    change jamais sous son nom (tiré au hasard), et la base restaurée ne pointe que vers
    ceux de l'archive."""
    root = Path(settings.MEDIA_ROOT)
    for name in names:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
