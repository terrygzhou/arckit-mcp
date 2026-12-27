"""Security regressions (EYWA-411): path handling of client-supplied ids.

Project ids are bare 3-digit numbers minted by seed_context; every tool
that joins one into a path must reject ``../`` / ``/`` segments instead
of letting them escape ``projects/``, and command/reference tokens must
stay inside their plugin dir.
"""

from __future__ import annotations

import pytest

from arckit_mcp.server import (
    _project_dir,
    _resolve_command_content,
    check_gates,
    persist_artifact,
    persist_intake,
    seed_context,
)


def test_project_dir_rejects_traversal_and_non_digits():
    with pytest.raises(ValueError):
        _project_dir("../escape")
    with pytest.raises(ValueError):
        _project_dir("001/evil")
    with pytest.raises(ValueError):
        _project_dir("abc")
    assert _project_dir("1").name == "001"


def test_check_gates_rejects_bad_project_id():
    with pytest.raises(ValueError):
        check_gates("requirements", "../../etc")


def test_persist_artifact_normalizes_and_validates_sequence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert persist_artifact("1", "PRIN", "# x")["written"] is True
    assert (tmp_path / "projects" / "001" / "ARC-001-PRIN-v1.0.md").exists()
    assert persist_artifact("nope", "PRIN", "# x")["written"] is False
    for bad in (0, 1000, True, "2"):
        assert persist_artifact("001", "ADR", "# x", sequence=bad)["written"] is False


def test_persist_intake_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = persist_intake("001", "../secret")
    assert result["found"] is False and "error" in result


def test_seed_context_missing_folder_leaves_no_orphan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = seed_context("Ghost Project", context_folder=str(tmp_path / "nope"))
    assert result["project_id"] is None and "error" in result
    assert not (tmp_path / "projects").exists() or not list((tmp_path / "projects").iterdir())


def test_seed_context_rejects_blank_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert seed_context("  ")["project_id"] is None
    assert seed_context("!!!")["project_id"] is None


def test_seed_context_skips_symlinks_escaping_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    src = tmp_path / "refs"
    src.mkdir()
    (src / "inside.txt").write_text("inside")
    (src / "link.txt").symlink_to(outside)
    result = seed_context("Link Test", context_folder=str(src))
    assert result["files_imported"] == 1
    dest = tmp_path / "projects" / result["project_id"] / "external"
    assert (dest / "inside.txt").exists()
    assert not (dest / "link.txt").exists()


def test_command_ref_token_cannot_escape_plugin_dir(tmp_path):
    plugin = tmp_path / "plugins" / "arckit-claude"
    (plugin / "commands").mkdir(parents=True)
    (plugin / "references").mkdir(parents=True)
    (tmp_path / "secret.md").write_text("SECRET")
    (plugin / "references" / "ok.md").write_text("OK")
    (plugin / "commands" / "requirements.md").write_text(
        "See ${CLAUDE_PLUGIN_ROOT}/references/ok.md and "
        "${CLAUDE_PLUGIN_ROOT}/../../secret.md"
    )
    result = _resolve_command_content("requirements", tmp_path)
    assert result["available"] is True
    assert result["refs"].get("references/ok") == "OK"  # keyed by the token as written
    assert all("SECRET" not in v for v in result["refs"].values())
