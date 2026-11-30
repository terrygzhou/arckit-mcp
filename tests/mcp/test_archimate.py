"""Tests for the ArchiMate emit pipeline (arckit_mcp.archimate).

Covered:

* build_puml: source shape (pinned include, layout, element/relationship
  macros), label escaping, and validation errors (bad id, unknown element
  type, unknown relationship type, dangling relationship endpoint, empty
  elements, bad layout, empty title);
* check_self_contained: W3C namespace URLs allowed, other external URLs and
  non-local xlink:href flagged;
* emit_archimate: writes the SVG artefact under projects/{pid}/diagrams/,
  auto-assigns the next sequence number, returns the inline source, and
  degrades gracefully when rendering is unavailable;
* emit_archimate end-to-end render (skipped when java/jar is missing).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from arckit_mcp.archimate import (
    build_puml,
    check_self_contained,
    emit_archimate,
    render_svg,
    _find_jar,
)


def _elements():
    return [
        {"id": "bProcess", "type": "business_process", "label": "Claims intake"},
        {"id": "aComp", "type": "application_component", "label": "Claims admin"},
        {"id": "tNode", "type": "technology_node", "label": "Platform node"},
    ]


def _relationships():
    return [
        {"from": "aComp", "to": "bProcess", "type": "realization", "label": "realizes"},
        {"from": "aComp", "to": "tNode", "type": "access_rw"},
    ]


# --- build_puml -------------------------------------------------------------

def test_build_puml_source_shape():
    src = build_puml("My View", _elements(), _relationships())
    assert src.startswith("@startuml\n")
    assert 'title My View' in src
    assert "!include <archimate/Archimate>" in src
    assert "LAYOUT_TOP_DOWN()" in src
    assert 'Business_Process(bProcess, "Claims intake")' in src
    assert 'Application_Component(aComp, "Claims admin")' in src
    assert 'Technology_Node(tNode, "Platform node")' in src
    assert 'Rel_Realization(aComp, bProcess, "realizes")' in src
    assert "Rel_Access_rw(aComp, tNode)" in src
    assert src.rstrip().endswith("@enduml")


def test_build_puml_left_right_layout():
    src = build_puml("T", _elements(), layout="left_right")
    assert "LAYOUT_LEFT_RIGHT()" in src


def test_build_puml_escapes_quotes_in_labels():
    src = build_puml("T", [{"id": "e1", "type": "business_process", "label": 'He said "hi"'}])
    assert "He said 'hi'" in src
    assert '"hi"' not in src


def test_build_puml_rejects_bad_element_id():
    with pytest.raises(ValueError, match="invalid"):
        build_puml("T", [{"id": "1bad", "type": "business_process", "label": "x"}])


def test_build_puml_rejects_unknown_element_type():
    with pytest.raises(ValueError, match="unknown element type"):
        build_puml("T", [{"id": "e1", "type": "nonsense", "label": "x"}])


def test_build_puml_rejects_duplicate_id():
    with pytest.raises(ValueError, match="duplicate"):
        build_puml("T", [
            {"id": "e1", "type": "business_process", "label": "a"},
            {"id": "e1", "type": "business_service", "label": "b"},
        ])


def test_build_puml_rejects_dangling_relationship_endpoint():
    with pytest.raises(ValueError, match="not a declared element"):
        build_puml("T", _elements(), [{"from": "aComp", "to": "ghost", "type": "flow"}])


def test_build_puml_rejects_unknown_relationship_type():
    with pytest.raises(ValueError, match="unknown relationship type"):
        build_puml("T", _elements(), [{"from": "aComp", "to": "bProcess", "type": "teleports"}])


def test_build_puml_rejects_empty_elements():
    with pytest.raises(ValueError, match="at least one element"):
        build_puml("T", [])


def test_build_puml_rejects_empty_title():
    with pytest.raises(ValueError, match="title"):
        build_puml("  ", _elements())


def test_build_puml_rejects_bad_layout():
    with pytest.raises(ValueError, match="unknown layout"):
        build_puml("T", _elements(), layout="diagonal")


# --- check_self_contained ----------------------------------------------------

def test_self_contained_accepts_w3c_namespaces():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="#a"/></svg>'
    ok, violations = check_self_contained(svg)
    assert ok
    assert violations == []


def test_self_contained_flags_external_url_and_href():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/x.png"/><use xlink:href="https://example.com/y"/></svg>'
    ok, violations = check_self_contained(svg)
    assert not ok
    assert any("external URL" in v for v in violations)
    assert any("non-local xlink:href" in v for v in violations)


# --- emit_archimate ----------------------------------------------------------

def test_emit_archimate_writes_svg_and_returns_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = emit_archimate("001", "Claims intake", _elements(), _relationships())
    assert result["written"] is True
    assert result["rendered"] is True
    assert result["self_contained"] is True
    assert result["sequence"] == 1
    path = Path(result["path"])
    assert path.is_file()
    assert path.name == "ARC-001-ARCH-001-v1.0.svg"
    assert "!include <archimate/Archimate>" in result["source"]


def test_emit_archimate_auto_sequence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = emit_archimate("001", "V1", _elements())
    second = emit_archimate("001", "V2", _elements())
    assert first["sequence"] == 1
    assert second["sequence"] == 2


def test_emit_archimate_validation_error_returns_dict(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = emit_archimate("001", "T", [{"id": "bad id!", "type": "business_process"}])
    assert result["written"] is False
    assert "error" in result
    assert not (tmp_path / "projects").exists()


def test_emit_archimate_graceful_degradation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ARCKIT_PLANTUML_JAR", "/nonexistent/plantuml.jar")
    monkeypatch.setattr("arckit_mcp.archimate._JAR_CANDIDATES", ())
    result = emit_archimate("001", "T", _elements(), _relationships())
    assert result["rendered"] is False
    assert result["written"] is False
    assert result["path"] is None
    assert result["warnings"]
    # source is still returned for inline embedding
    assert "!include <archimate/Archimate>" in result["source"]


def test_emit_archimate_render_disabled(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = emit_archimate("001", "T", _elements(), render=False)
    assert result["rendered"] is False
    assert result["written"] is False
    assert result["source"].startswith("@startuml")


def test_render_svg_missing_jar(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCKIT_PLANTUML_JAR", "/nonexistent/plantuml.jar")
    monkeypatch.setattr("arckit_mcp.archimate._JAR_CANDIDATES", ())
    ok, reason = render_svg("@startuml\n@enduml\n", tmp_path / "out.svg")
    assert ok is False
    assert "jar" in reason.lower()


@pytest.mark.skipif(
    shutil.which("java") is None or _find_jar() is None,
    reason="java or PlantUML jar unavailable",
)
def test_render_svg_real_render(tmp_path):
    src = build_puml("Real", _elements(), _relationships())
    ok, reason = render_svg(src, tmp_path / "out.svg")
    assert ok, reason
    text = (tmp_path / "out.svg").read_text(encoding="utf-8", errors="replace")
    assert text.lstrip().startswith("<")
    self_contained, violations = check_self_contained(text)
    assert self_contained, violations
