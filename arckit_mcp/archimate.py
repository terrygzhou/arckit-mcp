"""ArchiMate diagram emission pipeline.

Emits an ArchiMate view as a generated artefact:

* builds a PlantUML source string from a structured element/relationship
  spec (pinned ``!include <archimate/Archimate>`` stdlib, PlantUML 1.2026.8),
* renders it to a self-contained SVG via the pinned PlantUML jar (offline),
* verifies the SVG is self-contained (no external URLs beyond W3C namespace
  declarations; ``xlink:href`` limited to local ``#anchors``),
* persists the SVG as ``projects/{pid}/diagrams/ARC-{pid}-ARCH-{NNN}-v1.0.svg``.

The PlantUML source is returned inline in the payload (the caller embeds it
in the ARCH markdown artefact); the only new file emitted is the ``.svg``.
Rendering degrades gracefully: if Java or the pinned jar is unavailable the
source is still returned with ``rendered: False`` and a reason.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# Pinned include line (arc-kit skills/plantuml-syntax/references/archimate.md).
INCLUDE_LINE = "!include <archimate/Archimate>"

# Element macro registry: lowercase-underscore type -> PlantUML macro.
ELEMENT_MACROS: dict[str, str] = {
    # Motivation
    "motivation_stakeholder": "Motivation_Stakeholder",
    "motivation_driver": "Motivation_Driver",
    "motivation_goal": "Motivation_Goal",
    "motivation_outcome": "Motivation_Outcome",
    "motivation_assessment": "Motivation_Assessment",
    "motivation_requirement": "Motivation_Requirement",
    "motivation_constraint": "Motivation_Constraint",
    "motivation_principle": "Motivation_Principle",
    "motivation_value": "Motivation_Value",
    "motivation_meaning": "Motivation_Meaning",
    # Strategy
    "strategy_capability": "Strategy_Capability",
    "strategy_course_of_action": "Strategy_CourseOfAction",
    "strategy_resource": "Strategy_Resource",
    "strategy_value_stream": "Strategy_ValueStream",
    # Business
    "business_process": "Business_Process",
    "business_service": "Business_Service",
    "business_event": "Business_Event",
    "business_function": "Business_Function",
    "business_object": "Business_Object",
    "business_role": "Business_Role",
    "business_actor": "Business_Actor",
    "business_contract": "Business_Contract",
    "business_interaction": "Business_Interaction",
    "business_interface": "Business_Interface",
    "business_collaboration": "Business_Collaboration",
    "business_location": "Business_Location",
    "business_product": "Business_Product",
    "business_representation": "Business_Representation",
    # Application
    "application_component": "Application_Component",
    "application_service": "Application_Service",
    "application_process": "Application_Process",
    "application_event": "Application_Event",
    "application_function": "Application_Function",
    "application_interaction": "Application_Interaction",
    "application_interface": "Application_Interface",
    "application_collaboration": "Application_Collaboration",
    "application_data_object": "Application_DataObject",
    # Technology
    "technology_node": "Technology_Node",
    "technology_system_software": "Technology_SystemSoftware",
    "technology_device": "Technology_Device",
    "technology_service": "Technology_Service",
    "technology_process": "Technology_Process",
    "technology_function": "Technology_Function",
    "technology_event": "Technology_Event",
    "technology_interaction": "Technology_Interaction",
    "technology_interface": "Technology_Interface",
    "technology_collaboration": "Technology_Collaboration",
    "technology_communication_network": "Technology_CommunicationNetwork",
    "technology_path": "Technology_Path",
    "technology_artifact": "Technology_Artifact",
    # Physical
    "physical_distribution_network": "Physical_DistributionNetwork",
    "physical_equipment": "Physical_Equipment",
    "physical_facility": "Physical_Facility",
    "physical_material": "Physical_Material",
    # Implementation
    "implementation_plateau": "Implementation_Plateau",
    "implementation_work_package": "Implementation_WorkPackage",
    "implementation_deliverable": "Implementation_Deliverable",
    "implementation_event": "Implementation_Event",
    "implementation_gap": "Implementation_Gap",
    # Other
    "other_grouping": "Other_Grouping",
    "other_location": "Other_Location",
}

# Relationship macro registry: lowercase-underscore type -> PlantUML macro.
RELATIONSHIP_MACROS: dict[str, str] = {
    "access": "Rel_Access",
    "access_r": "Rel_Access_r",
    "access_rw": "Rel_Access_rw",
    "access_w": "Rel_Access_w",
    "aggregation": "Rel_Aggregation",
    "assignment": "Rel_Assignment",
    "association": "Rel_Association",
    "association_dir": "Rel_Association_dir",
    "composition": "Rel_Composition",
    "flow": "Rel_Flow",
    "influence": "Rel_Influence",
    "realization": "Rel_Realization",
    "serving": "Rel_Serving",
    "specialization": "Rel_Specialization",
    "triggering": "Rel_Triggering",
}

LAYOUTS: dict[str, str] = {
    "top_down": "LAYOUT_TOP_DOWN()",
    "left_right": "LAYOUT_LEFT_RIGHT()",
    "sketch": "LAYOUT_AS_SKETCH()",
}

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_W3C_NS = re.compile(
    r"^https?://(www\.w3\.org/(2000/svg|1999/xlink)|www\.w3\.org/2001/XMLSchema-instance)$"
)
_EXTERNAL_URL_RE = re.compile(r"https?://[^\"'\s<>]+")
_XLINK_HREF_RE = re.compile(r'xlink:href="([^"]+)"')

# Known PlantUML jar locations (env var wins).
_JAR_CANDIDATES = (
    "/home/terry/tools/plantuml.jar",
    "/tmp/plantuml/plantuml.jar",
)


def _escape_label(text: str) -> str:
    """Make a label safe inside a PlantUML quoted string."""
    return str(text).replace('"', "'").replace("\n", " ").strip()


def _validate_element(spec: dict, seen: set[str]) -> tuple[str, str, str]:
    if not isinstance(spec, dict):
        raise ValueError("each element must be an object {id, type, label}")
    eid = str(spec.get("id", "")).strip()
    if not _ID_RE.match(eid):
        raise ValueError(
            f"element id {eid!r} is invalid (must match {_ID_RE.pattern})"
        )
    if eid in seen:
        raise ValueError(f"duplicate element id {eid!r}")
    seen.add(eid)
    etype = str(spec.get("type", "")).strip().lower().replace("-", "_")
    macro = ELEMENT_MACROS.get(etype)
    if macro is None:
        raise ValueError(
            f"unknown element type {spec.get('type')!r}; "
            f"valid types: {sorted(ELEMENT_MACROS)}"
        )
    label = _escape_label(spec.get("label", eid))
    return eid, macro, label


def _validate_relationship(spec: dict, element_ids: set[str]) -> tuple[str, str, str, str]:
    if not isinstance(spec, dict):
        raise ValueError("each relationship must be an object {from, to, type, label}")
    src = str(spec.get("from", "")).strip()
    dst = str(spec.get("to", "")).strip()
    if src not in element_ids:
        raise ValueError(f"relationship source {src!r} is not a declared element")
    if dst not in element_ids:
        raise ValueError(f"relationship target {dst!r} is not a declared element")
    rtype = str(spec.get("type", "")).strip().lower().replace("-", "_")
    macro = RELATIONSHIP_MACROS.get(rtype)
    if macro is None:
        raise ValueError(
            f"unknown relationship type {spec.get('type')!r}; "
            f"valid types: {sorted(RELATIONSHIP_MACROS)}"
        )
    label = _escape_label(spec.get("label", ""))
    return src, dst, macro, label


def build_puml(
    title: str,
    elements: list[dict],
    relationships: list[dict] | None = None,
    layout: str = "top_down",
) -> str:
    """Build the PlantUML source for an ArchiMate view.

    Raises ``ValueError`` on any validation failure.
    """
    if not str(title).strip():
        raise ValueError("title is required")
    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}; valid: {sorted(LAYOUTS)}")
    if not isinstance(elements, list) or not elements:
        raise ValueError("at least one element is required")

    seen: set[str] = set()
    validated: list[tuple[str, str, str]] = []
    for spec in elements:
        validated.append(_validate_element(spec, seen))
    element_ids = {eid for eid, _, _ in validated}

    lines = [
        "@startuml",
        f'title {_escape_label(title)}',
        INCLUDE_LINE,
        "",
        LAYOUTS[layout],
        "",
    ]
    for eid, macro, label in validated:
        lines.append(f'{macro}({eid}, "{label}")')
    lines.append("")

    for spec in relationships or []:
        src, dst, macro, label = _validate_relationship(spec, element_ids)
        if label:
            lines.append(f'{macro}({src}, {dst}, "{label}")')
        else:
            lines.append(f"{macro}({src}, {dst})")

    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def _find_jar() -> Path | None:
    env = os.environ.get("ARCKIT_PLANTUML_JAR")
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file():
            return candidate
    for candidate in _JAR_CANDIDATES:
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def render_svg(puml_source: str, out_svg: Path, timeout: int = 120) -> tuple[bool, str]:
    """Render *puml_source* to *out_svg* via the pinned PlantUML jar.

    Returns ``(True, "")`` on success, else ``(False, reason)``. Never raises.
    """
    try:
        jar = _find_jar()
        if jar is None:
            return False, "PlantUML jar not found (set ARCKIT_PLANTUML_JAR)"
        if shutil.which("java") is None:
            return False, "java not found on PATH"
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "diagram.puml"
            src.write_text(puml_source, encoding="utf-8")
            proc = subprocess.run(
                ["java", "-jar", str(jar), "-tsvg", "-o", tmp, str(src)],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            produced = Path(tmp) / "diagram.svg"
            if proc.returncode != 0 or not produced.is_file():
                reason = (proc.stderr or proc.stdout or "").strip().splitlines()
                return False, (reason[-1] if reason else "PlantUML render failed")
            out_svg.parent.mkdir(parents=True, exist_ok=True)
            out_svg.write_bytes(produced.read_bytes())
            return True, ""
    except subprocess.TimeoutExpired:
        return False, f"PlantUML render timed out after {timeout}s"
    except Exception as exc:  # noqa: BLE001 - graceful degradation by design
        return False, f"PlantUML render failed: {exc}"


def check_self_contained(svg_text: str) -> tuple[bool, list[str]]:
    """Verify an SVG is self-contained.

    Returns ``(ok, violations)``. External URLs are allowed only for W3C
    namespace declarations; ``xlink:href`` values must be local ``#anchors``.
    """
    violations: list[str] = []
    for url in _EXTERNAL_URL_RE.findall(svg_text):
        if not _W3C_NS.match(url):
            violations.append(f"external URL: {url}")
    for href in _XLINK_HREF_RE.findall(svg_text):
        if not href.startswith("#"):
            violations.append(f"non-local xlink:href: {href}")
    return (not violations), violations


def _next_arch_sequence(diagrams_dir: Path, pid: str) -> int:
    best = 0
    pattern = re.compile(rf"^ARC-{pid}-ARCH-(\d{{3}})-v\d+\.\d+\.svg$")
    if diagrams_dir.is_dir():
        for f in diagrams_dir.iterdir():
            m = pattern.match(f.name)
            if m:
                best = max(best, int(m.group(1)))
    return best + 1


def emit_archimate(
    project_id: str,
    title: str,
    elements: list[dict],
    relationships: list[dict] | None = None,
    layout: str = "top_down",
    sequence: int | None = None,
    render: bool = True,
) -> dict:
    """Emit an ArchiMate diagram artefact for *project_id*.

    Returns a dict with ``source`` (PlantUML), ``path`` (SVG, when rendered),
    ``rendered``, ``self_contained``, ``sequence`` and ``warnings``.
    Validation failures return ``{"error": ..., "written": False}``.
    """
    try:
        source = build_puml(title, elements, relationships, layout)
    except ValueError as exc:
        return {"error": str(exc), "written": False}

    pid = str(project_id).zfill(3)
    diagrams_dir = Path("projects") / pid / "diagrams"
    if sequence is None:
        sequence = _next_arch_sequence(diagrams_dir, pid)
    filename = f"ARC-{pid}-ARCH-{int(sequence):03d}-v1.0.svg"
    out_svg = diagrams_dir / filename

    warnings: list[str] = []
    rendered = False
    self_contained: bool | None = None
    violations: list[str] = []

    if render:
        rendered, reason = render_svg(source, out_svg)
        if not rendered:
            warnings.append(f"SVG not rendered: {reason}")
        else:
            svg_text = out_svg.read_text(encoding="utf-8", errors="replace")
            self_contained, violations = check_self_contained(svg_text)
            if not self_contained:
                warnings.append("SVG is not self-contained: " + "; ".join(violations))

    return {
        "project_id": pid,
        "title": title,
        "sequence": int(sequence),
        "path": str(out_svg) if rendered else None,
        "source": source,
        "rendered": rendered,
        "self_contained": self_contained,
        "warnings": warnings,
        "written": rendered,
    }
