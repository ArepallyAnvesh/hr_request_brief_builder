import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import analyze, build_brief, build_followup  # noqa: E402

CASES = json.loads((ROOT / "sample_data" / "sample_requests.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_case(case):
    a = analyze(case["text"])
    missing = {c.key for c in a.missing}
    present = {c.key for c in a.checks if c.status == "present"}
    assert a.verdict == case["expected_verdict"]
    assert missing == set(case["expected_missing"])
    assert set(case["expected_present"]) <= present


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_followup_asks_only_missing(case):
    a = analyze(case["text"])
    mail = build_followup(a)
    bullets = [ln for ln in mail.splitlines() if ln.startswith("- ")]
    assert len(bullets) == len(a.missing)


def test_followup_does_not_reask_known_info():
    a = analyze(CASES[5]["text"])  # deadline, users, examples provided
    mail = build_followup(a).lower()
    assert "target date" not in mail and "who will use" not in mail and "examples:" not in mail
    assert "sharepoint" in mail  # access question is specific to the named system


def test_unnamed_system_count_is_asked():
    mail = build_followup(analyze(CASES[0]["text"]))
    assert "5 systems" in mail


def test_asap_is_not_a_date():
    a = analyze("Leave bot is giving wrong answers, fix ASAP.")
    assert a.check("deadline").status == "missing"
    assert "asap" in build_followup(a).lower()


def test_attachment_counts_as_examples():
    assert analyze(CASES[0]["text"], has_attachments=True).check("examples").status == "present"


def test_quoted_text_is_not_a_write_action():
    a = analyze('The bot answers "How do I reset my password?" wrongly. Fix it.')
    assert a.check("writes").status == "assumed"


def test_empty_input_does_not_crash():
    a = analyze("")
    assert a.verdict == "BLOCKED"
    assert build_brief(a) and build_followup(a)


def test_brief_has_sections_and_is_markdown():
    brief = build_brief(analyze(CASES[2]["text"]))
    for h in ("## 1. Client request", "## 8. Open questions", "## 10. Success criteria"):
        assert h in brief
    assert "READY" in brief
