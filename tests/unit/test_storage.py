import uuid
from datetime import date
from pathlib import Path

from app.documents import storage


def test_report_path_is_built_from_ids_only(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "storage_root", lambda: tmp_path)
    tenant, file_id = uuid.uuid4(), uuid.uuid4()
    path = storage.report_path(tenant, file_id)
    assert path == tmp_path / "reports" / str(tenant) / f"{file_id}.docx"
    assert path.parent.is_dir()


def test_storage_root_is_absolute_in_tests():
    assert storage.storage_root().is_absolute()
    assert "integrity-test-files-" in str(storage.storage_root())


def test_relative_storage_dir_starts_at_the_project_root(monkeypatch):
    class Settings:
        storage_dir = "output"

    monkeypatch.setattr(storage, "get_settings", lambda: Settings)
    assert storage.storage_root() == storage.PROJECT_ROOT / "output"


def test_absolute_storage_dir_is_used_as_it_is(monkeypatch, tmp_path):
    class Settings:
        storage_dir = str(tmp_path)

    monkeypatch.setattr(storage, "get_settings", lambda: Settings)
    assert storage.storage_root() == Path(tmp_path)


def test_display_filename():
    assert (
        storage.display_filename("client_brief", "Nile Foods", date(2026, 12, 10))
        == "client-brief_nile-foods_2026-12-10.docx"
    )


def test_display_filename_cannot_contain_path_characters():
    name = storage.display_filename("research_report", "../../etc/passwd & co", date(2026, 1, 2))
    assert "/" not in name and ".." not in name and "\\" not in name
    assert name.endswith("_2026-01-02.docx")


def test_display_filename_keeps_arabic_names_and_cuts_long_ones():
    assert "شركة" in storage.display_filename("client_brief", "شركة النيل", date(2026, 1, 2))
    long_name = storage.display_filename("client_brief", "x" * 200, date(2026, 1, 2))
    assert len(long_name) < 80


def test_display_filename_falls_back_when_the_name_has_no_letters():
    assert storage.display_filename("client_brief", "///", date(2026, 1, 2)).startswith(
        "client-brief_client_"
    )
