"""Sprint 13 — notices: CASE_MISMATCH and UNSUPPORTED_SYNTAX.

Spec: 200-po/sprints/sprint-13.md, File 3, and Spec Review M1 to M4.
A notice is not a finding. It never enters findings[] or counts, and it never
changes the exit code (D-INTEROP-006).
"""
from __future__ import annotations

import json

import pkms_lint
from conftest import BLOCK_UUID, FENCED_UUID

ORIGINAL_KEYS = {
    "tool", "version", "schema", "vault", "manifest_source", "files_scanned",
    "assets_skipped", "notes_without_frontmatter", "notes_without_id",
    "duplicate_ids", "counts", "findings",
}


def _doc(result):
    return json.loads(result.stdout)


def _notices(result, kind=None):
    return [n for n in _doc(result)["notices"] if kind is None or n["notice"] == kind]


# 1
def test_case_only_mismatch_is_a_notice_not_a_finding(run, case_vault):
    result = run(case_vault, "--json")
    assert result.exit_code == 0
    assert _doc(result)["findings"] == []
    case = _notices(result, "CASE_MISMATCH")
    assert len(case) == 1
    assert case[0]["key"] == "archive"
    assert case[0]["file"] == "notes/index.md"
    assert case[0]["line"] == 1
    assert case[0]["candidates"] == ["notes/Archive.md"]
    assert case[0]["detail"] is None


# 2
def test_a_case_only_mismatch_never_reports_ambiguous(run, case_vault):
    doc = _doc(run(case_vault, "--json"))
    assert doc["counts"]["AMBIGUOUS_WIKILINK"] == 0
    assert not [f for f in doc["findings"] if f["failure"] == "AMBIGUOUS_WIKILINK"]


# 3
def test_notices_never_change_the_exit_code(run, case_vault, logseq_vault):
    for vault in (case_vault, logseq_vault):
        doc = _doc(run(vault, "--json"))
        assert doc["findings"] == [] and doc["notices"]
        assert run(vault).exit_code == 0
        assert run(vault, "--json").exit_code == 0


# 4
def test_same_case_ambiguity_still_reports(run, plain_vault):
    """The regression guard for D3: two same-case Archive.md files stay ambiguous."""
    findings = _doc(run(plain_vault, "--json"))["findings"]
    ambiguous = [f for f in findings if f["failure"] == "AMBIGUOUS_WIKILINK"]
    assert len(ambiguous) == 1
    assert ambiguous[0]["key"] == "Archive"
    assert ambiguous[0]["candidates"] == ["notes/Archive.md", "notes/old/Archive.md"]


# 5
def test_block_reference_is_detected_and_not_resolved(run, logseq_vault):
    result = run(logseq_vault, "--json")
    assert _doc(result)["findings"] == []
    block = _notices(result, "UNSUPPORTED_SYNTAX")
    assert len(block) == 1
    assert block[0]["key"] == BLOCK_UUID
    assert block[0]["file"] == "notes/logseq-style.md"
    assert block[0]["line"] == 1
    assert block[0]["candidates"] == []


# 6
def test_a_block_reference_in_a_fenced_block_is_masked(run, logseq_vault):
    assert FENCED_UUID not in run(logseq_vault, "--json").stdout
    assert FENCED_UUID not in run(logseq_vault).stdout


# 7
def test_the_envelope_still_reports_schema_1(run, plain_vault):
    doc = _doc(run(plain_vault, "--json"))
    assert doc["schema"] == 1
    assert ORIGINAL_KEYS <= set(doc)
    assert set(doc) == ORIGINAL_KEYS | {"notices"}


# 8
def test_counts_still_sum_to_findings_with_notices_present(run, plain_vault, tmp_path):
    (plain_vault / "notes" / "case.md").write_text(
        f"See [[meeting Notes]] and (({BLOCK_UUID})).\n", encoding="utf-8"
    )
    doc = _doc(run(plain_vault, "--json"))
    assert {n["notice"] for n in doc["notices"]} == {"CASE_MISMATCH", "UNSUPPORTED_SYNTAX"}
    assert doc["findings"]
    assert sum(doc["counts"].values()) == len(doc["findings"])
    assert "CASE_MISMATCH" not in doc["counts"]
    assert "UNSUPPORTED_SYNTAX" not in doc["counts"]


# 9
def test_suggestions_still_fold_case(run, fold_vault):
    """[[GHOST NOTE]] is at distance 9 with case and 1 without. Only folding finds it."""
    findings = _doc(run(fold_vault, "--json"))["findings"]
    assert len(findings) == 1
    assert findings[0]["failure"] == "BROKEN_WIKILINK"
    assert findings[0]["suggestions"] == ["notes/Ghost notes.md"]


# 10
def test_the_notices_array_is_empty_not_absent_on_a_clean_vault(run, bare_vault):
    doc = _doc(run(bare_vault, "--json"))
    assert doc["findings"] == []
    assert doc["notices"] == []


# 11 — Spec Review M2: the headline fix
def test_case_twins_resolve_without_a_finding(run, twin_vault):
    result = run(twin_vault, "--json")
    assert result.exit_code == 0
    doc = _doc(result)
    assert doc["findings"] == []
    assert doc["notices"] == []


# 12 — Spec Review M4
def test_a_case_only_match_with_two_candidates_stays_ambiguous(run, case_ambiguous_vault):
    result = run(case_ambiguous_vault, "--json")
    assert result.exit_code == 1
    doc = _doc(result)
    assert doc["notices"] == []
    assert len(doc["findings"]) == 1
    assert doc["findings"][0]["failure"] == "AMBIGUOUS_WIKILINK"
    assert doc["findings"][0]["candidates"] == ["notes/Archive.md", "notes/old/Archive.md"]


# 13 — text output
def test_the_text_report_prints_the_notices_block(run, case_vault):
    (case_vault / "notes" / "logseq.md").write_text(
        f"Ref (({BLOCK_UUID})) here.\n", encoding="utf-8"
    )
    result = run(case_vault)
    assert result.exit_code == 0
    out = result.stdout
    assert "Notices (informational — these never change the exit code):" in out
    assert "CASE_MISMATCH        archive  differs only in case from: notes/Archive.md" in out
    assert f"UNSUPPORTED_SYNTAX   (({BLOCK_UUID}))" in out
    assert "BROKEN_WIKILINK      archive" not in out
    # Spec Review m4: the notices block follows the summary.
    assert out.index("Summary:") < out.index("Notices (")


# 14 — Spec Review m1
def test_notices_sort_by_file_then_line(run, tmp_path):
    root = tmp_path / "order"
    (root / "a").mkdir(parents=True)
    (root / "a" / "Target.md").write_text("x\n", encoding="utf-8")
    (root / "a" / "note.md").write_text(
        f"(({BLOCK_UUID}))\n[[target]]\n", encoding="utf-8"
    )
    notices = _doc(run(root, "--json"))["notices"]
    assert [(n["line"], n["notice"]) for n in notices] == [
        (1, "UNSUPPORTED_SYNTAX"), (2, "CASE_MISMATCH"),
    ]


def test_the_version_is_0_4_0():
    assert pkms_lint.__version__ == "0.4.0"
