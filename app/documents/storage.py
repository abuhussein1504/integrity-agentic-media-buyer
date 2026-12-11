import re
import uuid
from datetime import date
from pathlib import Path

from app.config import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def storage_root() -> Path:
    path = Path(get_settings().storage_dir)
    return path if path.is_absolute() else PROJECT_ROOT / path


def report_path(tenant_id: uuid.UUID, file_id: uuid.UUID) -> Path:
    """Path on disk. Built only from ids, never from text the model wrote."""
    folder = storage_root() / "reports" / str(tenant_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{file_id}.docx"


def display_filename(kind_key: str, client_name: str, day: date) -> str:
    """The name the user sees, for example client-brief_nile-foods_2026-12-10.docx."""
    slug = re.sub(r"\W+", "-", client_name.lower()).strip("-_")[:40] or "client"
    return f"{kind_key.replace('_', '-')}_{slug}_{day.isoformat()}.docx"
