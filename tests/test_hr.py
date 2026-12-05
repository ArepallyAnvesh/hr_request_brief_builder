import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from audit import log_event, read_log  # noqa: E402
from hr import analyze_hr, build_hr_brief, build_hr_followup, mask_pii  # noqa: E402

CASES = json.loads((ROOT / "sample_data" / "hr_requests.json").read_text(encoding="utf-8"))
IDS = [c["id"] for c in CASES]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_case(case):
    a = analyze_hr(case["text"])
    assert a.rtype == case["expected_type"]
    assert a.verdict == case["expected_verdict"]
    assert {c.key for c in a.missing} == set(case["expected_missing"])


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_followup_asks_only_missing(case):
    a = analyze_hr(case["text"])
    bullets = [ln for ln in build_hr_followup(a).splitlines() if ln.startswith("- ")]
    assert len(bullets) == len(a.missing)


def test_mask_pii_all_types():
    t = ("Mail a.b@x.com, call +91 98765 43210, Aadhaar 1234 5678 9012, PAN ABCDE1234F, "
         "EMP-1234, salary ₹12,00,000, account 123456789012")
    m, counts = mask_pii(t)
    for raw in ("a.b@x.com", "98765", "1234 5678", "ABCDE1234F", "EMP-1234", "12,00,000", "123456789012"):
        assert raw not in m
    assert set(counts) >= {"EMAIL", "PHONE", "AADHAAR", "PAN", "EMP_ID", "SALARY"}


def test_brief_masks_pii_by_default_and_can_show_raw():
    a = analyze_hr(CASES[3]["text"])  # has email, phone, EMP id
    masked = build_hr_brief(a)
    raw = build_hr_brief(a, mask=False)
    assert "arjun.nair@acme.com" not in masked and "9876543210" not in masked and "EMP-4821" not in masked
    assert "arjun.nair@acme.com" in raw


def test_checks_run_on_raw_text_even_with_pii():
    assert analyze_hr(CASES[3]["text"]).check("employee").evidence == "EMP-4821"


def test_attachment_counts_as_proof():
    a = analyze_hr(CASES[5]["text"], has_attachments=True)
    assert a.check("proof").status == "present"


def test_data_change_followup_warns_about_sharing_ids():
    assert "HR portal" in build_hr_followup(analyze_hr(CASES[5]["text"]))


def test_empty_input_does_not_crash():
    a = analyze_hr("")
    assert a.verdict == "BLOCKED"
    assert build_hr_brief(a) and build_hr_followup(a)


def test_audit_log_stores_only_masked_text(tmp_path):
    p = tmp_path / "log.jsonl"
    a = analyze_hr(CASES[3]["text"])
    log_event("analyzed", a, actor="Asha", path=p)
    log_event("approved", a, actor="Asha", note="ok", path=p)
    raw = p.read_text(encoding="utf-8")
    assert "arjun.nair@acme.com" not in raw and "9876543210" not in raw and "EMP-4821" not in raw
    rows = read_log(p)
    assert [r["action"] for r in rows] == ["analyzed", "approved"]
    assert rows[0]["pii_found"]["EMAIL"] == 1
