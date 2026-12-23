"""Project workspaces: IDs, isolation, inputs."""

import json

import pytest

from sow_generator.projects.workspace import ProjectError

from .conftest import BRD_ITEMS, make_docx, make_eml


@pytest.mark.parametrize("bad", ["../escape", "A-Upper", "x", "has space", "-leading", "trailing-", "a" * 65])
def test_project_ids_are_validated(workspace, bad):
    with pytest.raises(ProjectError, match="Project IDs"):
        workspace.create(bad, "Name")


def test_create_load_list_and_duplicate(workspace):
    workspace.create("acme-portal", "ACME Supplier Portal")
    assert workspace.load("acme-portal").name == "ACME Supplier Portal"
    assert [p.project_id for p in workspace.list_projects()] == ["acme-portal"]
    with pytest.raises(ProjectError, match="already exists"):
        workspace.create("acme-portal", "Again")
    with pytest.raises(ProjectError, match="not found"):
        workspace.load("missing-project")


def test_inputs_get_sequential_ids_and_isolated_copies(workspace, tmp_path, settings):
    workspace.create("acme-portal", "ACME")
    brd = make_docx(tmp_path / "brd.docx", BRD_ITEMS)
    mail = make_eml(tmp_path / "mail.eml", "Go-live", "Live before Q3.")

    [r1] = workspace.add_inputs("acme-portal", brd, "brd", provided_by="Client PM")
    [r2] = workspace.add_inputs("acme-portal", mail, "email")
    assert (r1.input_id, r2.input_id) == ("IN-001", "IN-002")

    project = workspace.load("acme-portal")
    stored = settings.projects_dir / "acme-portal" / "inputs" / "IN-001.docx"
    assert stored.read_bytes() == brd.read_bytes()
    assert project.get_input("IN-001").provided_by == "Client PM"


def test_duplicate_content_is_unchanged(workspace, tmp_path):
    workspace.create("acme-portal", "ACME")
    brd = make_docx(tmp_path / "brd.docx", BRD_ITEMS)
    workspace.add_input("acme-portal", brd, "brd")
    again = workspace.add_input("acme-portal", brd, "brd")
    assert again.status == "unchanged" and again.input_id == "IN-001"


def test_projects_are_isolated(workspace, tmp_path, settings):
    brd = make_docx(tmp_path / "brd.docx", BRD_ITEMS)
    for pid in ("project-one", "project-two"):
        workspace.create(pid, pid)
        assert workspace.add_input(pid, brd, "brd").input_id == "IN-001"
    workspace.remove_input("project-one", "IN-001")
    assert workspace.load("project-one").inputs == []
    assert (settings.projects_dir / "project-two" / "inputs" / "IN-001.docx").exists()
    assert not (settings.projects_dir / "project-one" / "inputs" / "IN-001.docx").exists()


def test_removed_ids_are_not_reused(workspace, tmp_path):
    workspace.create("acme-portal", "ACME")
    workspace.add_input("acme-portal", make_docx(tmp_path / "a.docx", [("p", "Alpha text.")]), "brd")
    workspace.remove_input("acme-portal", "IN-001")
    result = workspace.add_input("acme-portal", make_docx(tmp_path / "b.docx", [("p", "Beta text.")]), "brd")
    assert result.input_id == "IN-002"


def test_folder_add_and_rejections_are_reported(workspace, tmp_path, settings):
    workspace.create("acme-portal", "ACME")
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "notes.md").write_text("# Notes\nScope agreed.\n", encoding="utf-8")
    (folder / "fake.pdf").write_text("not a pdf")
    (folder / "data.xlsx").write_text("ignored")
    results = {r.file_name: r for r in workspace.add_inputs("acme-portal", folder, "meeting_notes")}
    assert results["notes.md"].status == "added"
    assert results["fake.pdf"].status == "failed"
    assert "data.xlsx" not in results
    events = [json.loads(line)["event"] for line in settings.audit_log_path.read_text().splitlines()]
    assert "project_input_rejected" in events


def test_unknown_input_removal(workspace):
    workspace.create("acme-portal", "ACME")
    with pytest.raises(ProjectError, match="not found"):
        workspace.remove_input("acme-portal", "IN-999")
