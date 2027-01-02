"""Arc-kit sync: doc types / commands added upstream since the last sync.

Pins the regeneration from arc-kit HEAD (strategy chain — SPLN/SROAD/SREC,
ADM phase map — PHMAP, principles-compliance rewrite — PRIN-COMP, and the
Zachman overlay — ZACH/ZWHA/ZHOW/ZWHR/ZWHO/ZWHEN/ZWHY) so a future
``arckit-mcp-sync`` run that drops one fails here instead of silently
degrading the relay to a generic placeholder.

The generated tables themselves are checked for *presence* only; exact
gate values stay the generators' job (arc-kit parity tests cover those).
"""

from __future__ import annotations

import pytest

from arckit_mcp._registry import DOC_TYPES, KNOWN_TYPES
from arckit_mcp.gates import GATE_TIERS
from arckit_mcp.handoffs import HANDOFFS
from arckit_mcp.intake import COVERAGE
from arckit_mcp.server import (
    _command_doc_types,
    _command_key,
    list_commands,
    next_step,
    persist_artifact,
    run_command,
)

NEW_DOC_TYPES = {
    "SROAD": "Strategy Roadmap",
    "SPLN": "Strategy Plan",
    "SREC": "Strategy Reconciliation",
    "PHMAP": "ADM Phase Map",
    "ZACH": "Zachman Framework Overview",
    "ZWHA": "Zachman What (Data)",
    "ZHOW": "Zachman How (Function)",
    "ZWHR": "Zachman Where (Network)",
    "ZWHO": "Zachman Who (People)",
    "ZWHEN": "Zachman When (Time)",
    "ZWHY": "Zachman Why (Motivation)",
}

NEW_COMMANDS = {
    "adm-phase-map": ["PHMAP"],
    "adr-lifecycle": ["ADR"],
    "principles-compliance": ["PRIN-COMP"],
    "strategy-plan": ["SPLN"],
    "strategy-reconcile": ["SREC"],
    "strategy-roadmap": ["SROAD"],
    "zachman": ["ZACH"],
    "zachman-what": ["ZWHA"],
    "zachman-how": ["ZHOW"],
    "zachman-where": ["ZWHR"],
    "zachman-who": ["ZWHO"],
    "zachman-when": ["ZWHEN"],
    "zachman-why": ["ZWHY"],
}

NEW_GATE_KEYS = {
    "arckit-claude/adm-phase-map",
    "arckit-claude/adr-lifecycle",
    "arckit-claude/strategy-plan",
    "arckit-claude/strategy-planner",
    "arckit-claude/strategy-reconcile",
    "arckit-claude/strategy-roadmap",
    "arckit-claude/strategy-umbrella",
    *(f"arckit-zachman/{name}" for name in NEW_COMMANDS if name.startswith("zachman")),
}


def test_new_doc_types_registered_with_names() -> None:
    for code, name in NEW_DOC_TYPES.items():
        assert code in KNOWN_TYPES, f"{code} missing from KNOWN_TYPES after sync"
        assert DOC_TYPES[code]["name"] == name, f"{code}: {DOC_TYPES.get(code)}"


def test_new_doc_types_have_intake_coverage_entry() -> None:
    # All new types are no-static-questions (their templates carry no
    # parseable intake block yet), so the relay degrades to placeholders —
    # but COVERAGE must still total them.
    for code in NEW_DOC_TYPES:
        assert COVERAGE[code] == "no-static-questions", code


def test_new_commands_have_gate_tier_entries() -> None:
    missing = NEW_GATE_KEYS - set(GATE_TIERS)
    assert not missing, f"GATE_TIERS missing after sync: {sorted(missing)}"


def test_new_commands_map_to_their_doc_type() -> None:
    for name, expected in NEW_COMMANDS.items():
        assert _command_doc_types(_command_key(name)) == expected, name


def test_zachman_handoffs_point_at_interrogatives() -> None:
    targets = {t for t, *_ in HANDOFFS["arckit-zachman/zachman"]}
    assert targets == {
        "zachman-what", "zachman-how", "zachman-where",
        "zachman-who", "zachman-when", "zachman-why",
    }


def test_list_commands_includes_zachman_tools() -> None:
    by_tool = {c["tool"]: c for c in list_commands()}
    for name in NEW_COMMANDS:
        if name.startswith("zachman"):
            entry = by_tool[f"arckit.{name.replace('-', '_')}"]
            assert entry["overlay"] == "zachman", entry
            assert entry["command"] == name


def test_next_step_from_zachman_recommends_an_interrogative() -> None:
    result = next_step("001", completed=["zachman"])
    assert result["next"] in {
        "zachman-what", "zachman-how", "zachman-where",
        "zachman-who", "zachman-when", "zachman-why",
    }


def test_strategy_plan_relay_reports_spln_and_nonempty_intake(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    relay = run_command("strategy-plan", "001")
    assert relay["doc_type"] == "SPLN"
    assert relay["intake"], "new command must not relay an empty intake"
    assert relay["gate_blocked"] is False  # no MANDATORY gates


@pytest.mark.parametrize("code", list(NEW_DOC_TYPES))
def test_persist_artifact_accepts_new_codes(code, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = persist_artifact("001", code, "# stub\n")
    assert result["written"] is True, result
    assert result["path"].endswith(f"ARC-001-{code}-v1.0.md"), result
