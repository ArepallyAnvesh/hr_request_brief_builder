"""
HR request engine: classify an HR request, check the fields HR needs for that
request type, mask personal data, and draft the follow-up + brief.

Fully rule-based (no LLM, no network). Checks run LOCALLY on the raw text;
masking is applied before anything is sent to an LLM, written to the audit
log, or (optionally) exported.

Public API
----------
analyze_hr(text, has_attachments=False) -> HRAnalysis
mask_pii(text) -> (masked_text, {label: count})
build_hr_followup(a, requester_name="", sender_name="") -> str
build_hr_brief(a, mask=True) -> str
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

from engine import DATE_RE, Check

# --------------------------------------------------------------------------- #
# PII masking (India-oriented)
# --------------------------------------------------------------------------- #

PII_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")),
    ("EMP_ID", re.compile(r"\bEMP-?\d{3,}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")),
    ("SALARY", re.compile(
        r"(?:₹|\bRs\.?|\bINR)\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:lakhs?|lpa|k|cr|crores?))?"
        r"|\b\d+(?:\.\d+)?(?:\s?-\s?\d+(?:\.\d+)?)?\s?(?:lpa|lakhs?|lacs?)\b", re.I)),
    ("ACCOUNT_NO", re.compile(r"(?<!\d)\d{9,18}(?!\d)")),
]


def mask_pii(text: str) -> tuple[str, dict]:
    """Replace personal identifiers with [LABEL] placeholders. Names are NOT masked."""
    counts: dict[str, int] = {}
    for label, rx in PII_PATTERNS:
        text, n = rx.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return text, counts


# --------------------------------------------------------------------------- #
# Vocabulary + small helpers
# --------------------------------------------------------------------------- #

_NAME = r"[A-Z][a-z]+(?:\s[A-Z][a-z]+)?"
_STOP = {
    "we", "i", "he", "she", "it", "they", "the", "this", "that", "please", "employee",
    "manager", "hr", "team", "our", "his", "her", "their", "hiring", "new", "need",
    "want", "also", "can", "could", "kindly", "hello", "hi", "thanks", "there",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "diwali", "holi", "today",
    "tomorrow", "next", "payroll", "policy", "leave", "bank", "address",
}
CITIES = (r"bengaluru|bangalore|mumbai|delhi|ncr|gurugram|gurgaon|noida|hyderabad|"
          r"chennai|pune|kolkata|ahmedabad|jaipur|kochi|remote|hybrid|on-?site|"
          r"work from home|wfh|office")
ROLES = (r"engineers?|developers?|analysts?|accountants?|designers?|executives?|associates?|"
         r"recruiters?|(?<!hiring )(?<!reporting )managers?|consultants?|interns?|leads?|directors?|"
         r"specialists?|officers?|scientists?|administrators?|coordinators?|representatives?|"
         r"architects?|testers?|writers?")
NUMS = r"\d+|one|two|three|four|five|six|seven|eight|nine|ten|an?"
DEPTS = (r"finance|engineering|sales|marketing|support|operations|legal|product|design|"
         r"accounts|admin|data|procurement|customer success")
DURATION_RE = re.compile(
    r"\b(?:\d+|a|one|two|three|four|five)\s+(?:working\s+)?(?:days?|weeks?|months?)\b", re.I)
WITHIN_RE = re.compile(r"\bwithin\s+\d+\s+(?:days?|weeks?|months?)\b", re.I)


def _ok_name(n: str) -> bool:
    return n.split()[0].lower() not in _STOP


def _named_after(text: str, cue: str) -> str:
    rx = re.compile(rf"(?i:\b(?:{cue})\b)\W{{0,4}}(?:(?i:is|are|will be|name|for|called)\W+)?({_NAME})")
    for m in rx.finditer(text):
        if _ok_name(m.group(1)):
            return m.group(0).strip()
    return ""


def _named_before(text: str, cue: str) -> str:
    rx = re.compile(rf"({_NAME})\W{{0,3}}(?:(?i:is|are|will be|as))?\s*(?:the\s+)?(?i:\b(?:{cue})\b)")
    for m in rx.finditer(text):
        if _ok_name(m.group(1)):
            return m.group(0).strip()
    return ""


_VERBS = (r"wants|needs|requests?|requested|is|has|asked|would|was|will|should|can|"
          r"joins|joining|submitted")


def _named_with_verb(text: str) -> str:
    rx = re.compile(rf"({_NAME})(?=(?:'s|’s)\b|\s+(?:{_VERBS})\b)")
    for m in rx.finditer(text):
        if _ok_name(m.group(1)):
            return m.group(1)
    return ""


def _rx(pattern: str, flags=re.I):
    compiled = re.compile(pattern, flags)

    def find(text: str) -> str:
        m = compiled.search(text)
        return m.group(0).strip() if m else ""
    return find


def _date(text: str) -> str:
    m = WITHIN_RE.search(text) or DATE_RE.search(text)
    return m.group(0) if m else ""


def _date_or_duration(text: str) -> str:
    return _date(text) or (DURATION_RE.search(text).group(0) if DURATION_RE.search(text) else "")


def _employee(text: str) -> str:
    m = re.search(r"\bEMP-?\d{3,}\b", text)
    if m:
        return m.group(0)
    return _named_with_verb(text) or _named_after(text, "employee|for|of|name")


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _short(text: str, n: int = 60) -> str:
    t = re.sub(r"\s+", " ", text).strip().rstrip(".")
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0].rstrip(",;:-") + "…"


# --------------------------------------------------------------------------- #
# Request types
# --------------------------------------------------------------------------- #
# Each field: (key, label, finder(text)->evidence or "", follow-up question)

TYPES: dict[str, dict] = {
    "hiring": {
        "label": "Hiring request",
        "sensitivity": "Medium (budget)",
        "approver": "HR business partner + finance (budget owner)",
        "keywords": re.compile(
            r"(?<!new )\bhir(?:e|es|ing|ed)\b|\brecruit\w*|\bvacanc\w+|\bopenings?\b|\brequisition|"
            r"\bbackfill|\bjob description|\bheadcount|\bpositions?\b", re.I),
        "fields": [
            ("role", "Role / title", _rx(rf"\b(?:{ROLES})\b"),
             "Role: what is the job title and team?"),
            ("headcount", "Number of openings",
             _rx(rf"\b(?:{NUMS})\s+(?:[\w-]+\s+){{0,3}}?(?:{ROLES}|positions?|openings?|hires?|vacanc\w+)\b"),
             "Openings: how many people are we hiring?"),
            ("location", "Location / work mode", _rx(rf"\b(?:{CITIES})\b"),
             "Location: which city, and remote, hybrid or on-site?"),
            ("budget", "Salary budget / band",
             _rx(r"(?:₹|\brs\.?|\binr)\s?\d|\b\d+(?:\.\d+)?(?:\s?-\s?\d+(?:\.\d+)?)?\s?(?:lpa|lakhs?|lacs?)\b|\bband\s?[a-z]?\d\b"),
             "Budget: what is the approved salary range or band?"),
            ("manager", "Hiring manager",
             lambda t: _named_after(t, "hiring manager|report(?:s|ing)? to|manager|approver|owner")
             or _named_before(t, "hiring manager|manager|approver"),
             "Hiring manager: who is the hiring manager (name)?"),
            ("target_date", "Target start / close date", _date,
             "Timing: by when should the role be filled (date or 'within N weeks')?"),
            ("justification", "Reason (backfill / new role)",
             _rx(r"backfill|replac\w+|new (?:role|position|headcount)|growth|expansion|resign\w*|attrition|approved headcount|budget approved"),
             "Reason: is this a backfill (for whom) or a new, approved headcount?"),
        ],
        "steps": [
            "Confirm headcount and budget with finance",
            "Draft job description from the role details; hiring manager reviews",
            "Open requisition in the ATS after approval",
            "Share interview panel and timeline with the hiring manager",
        ],
    },
    "leave_exception": {
        "label": "Leave exception request",
        "sensitivity": "Medium (personal reasons)",
        "approver": "Reporting manager + HR operations",
        "keywords": re.compile(r"\bleaves?\b|\btime off\b|\bcomp-?off\b|\bday off\b|\babsence\b|\bsabbatical\b", re.I),
        "fields": [
            ("employee", "Employee", _employee,
             "Employee: whose request is this (name or employee ID)?"),
            ("leave_type", "Leave type",
             _rx(r"\b(?:casual|sick|earned|privilege|maternity|paternity|comp-?off|compensatory|unpaid|lop|loss of pay|bereavement|marriage|sabbatical|medical|annual)\b"),
             "Leave type: which type (casual, sick, unpaid, comp-off…)?"),
            ("dates", "Dates / duration", _date_or_duration,
             "Dates: from which date to which date (or how many days)?"),
            ("reason", "Reason",
             _rx(r"because|due to|\breason\b|surgery|wedding|emergency|illness|funeral|exam|treatment|relocation|family|medical"),
             "Reason: what is the reason (a one-line category is enough)?"),
            ("basis", "Why it is an exception (balance / policy)",
             _rx(r"balance|exhaust\w*|no leave|\bleft\b|remaining|exceed\w*|beyond|policy|insufficient|quota|entitle\w*|negative"),
             "Exception: what makes this an exception — balance used up, or beyond policy limits?"),
            ("approver", "Manager approval",
             _rx(r"manager.{0,40}?(?:approv\w*|ok(?:ay)?|agreed|aware|consent\w*)|approv\w+ by|\bapprover\b|\bapproved\b|signed off|sign-off"),
             "Approval: has the reporting manager approved (and who is the approver)?"),
        ],
        "steps": [
            "Check leave balance and policy for the stated leave type",
            "Confirm manager approval is on record",
            "HR ops decides on the exception; employee is informed",
            "Update leave records after approval",
        ],
    },
    "data_change": {
        "label": "Employee data change",
        "sensitivity": "High (personal / financial data)",
        "approver": "HR operations, after employee confirmation and document check",
        "keywords": re.compile(
            r"\b(?:bank|address|designation|nominee|dob|date of birth|marital|payroll details|pan|aadhaar)\b|"
            r"\b(?:change|update|correct\w*|modify|amend)\b", re.I),
        "fields": [
            ("employee", "Employee", _employee,
             "Employee: whose record is this (name or employee ID)?"),
            ("field", "What changes",
             _rx(r"\b(?:bank|account details?|address|designation|nominee|dob|date of birth|marital status|pan|aadhaar|phone|mobile|emergency contact|legal name|name change)\b"),
             "Field: exactly which detail changes (bank, address, name…)?"),
            ("proof", "Supporting document",
             _rx(r"cancelled cheque|passbook|certificate|proof|document\w*|attach\w*|screenshot|submitted|uploaded|\bletter\b|aadhaar card|marriage|affidavit"),
             "Proof: which supporting document is available (please share it via the HR portal, not email)?"),
            ("authorization", "Employee request / approval",
             _rx(r"approv\w+|authori[sz]\w+|consent\w*|\bhas (?:asked|requested)\b|\b(?:employee|she|he|they) (?:asked|requested|confirmed)\b|requested by|raised (?:a )?ticket|request form"),
             "Authorisation: did the employee request this themselves, and who approves it?"),
            ("effective", "Effective date",
             lambda t: _date(t) or _rx(r"effective|immediately|next payroll|this payroll|payroll run")(t),
             "Timing: from which date should the change apply (e.g. which payroll cycle)?"),
        ],
        "steps": [
            "Verify the employee's identity and that they made the request",
            "Check the supporting document against the record",
            "HR ops applies the change in the HRIS after approval",
            "Confirm to the employee; keep the change in the audit log",
        ],
    },
    "onboarding": {
        "label": "New-joiner onboarding",
        "sensitivity": "Low",
        "approver": "HR operations + IT (access)",
        "keywords": re.compile(
            r"\bonboard\w*|\bnew (?:joiners?|hires?|employees?)\b|\bjoiner\b|\bjoins\b|\bjoining\b|"
            r"\binduction\b|\bday 1\b|\bwelcome kit\b", re.I),
        "fields": [
            ("name", "New joiner",
             lambda t: _named_after(t, r"new hires?|joiners?|onboard\w*|joining|candidate") or _named_with_verb(t),
             "New joiner: what is their name?"),
            ("join_date", "Joining date", _date,
             "Joining date: what is the date of joining?"),
            ("role_dept", "Role / team",
             _rx(rf"\b(?:{ROLES})\b|\b(?:{DEPTS})\b"),
             "Role: which job title and team?"),
            ("manager", "Reporting manager",
             lambda t: _named_after(t, r"manager|report(?:s|ing)? to|buddy|mentor"),
             "Manager: who will they report to (name)?"),
            ("location", "Location / work mode", _rx(rf"\b(?:{CITIES})\b"),
             "Location: which office, or remote?"),
            ("access", "Equipment & access needed",
             _rx(r"laptop|e-?mail|slack|teams|jira|github|vpn|access|account|badge|id card|software|sso|okta|tools?|equipment|desk"),
             "Setup: which equipment and system access does the joiner need (laptop, email, tools)?"),
        ],
        "steps": [
            "Create the HRIS record and send the joining checklist",
            "Raise IT requests for equipment and accounts (approval-gated)",
            "Assign a buddy and schedule day-1 induction",
            "Confirm everything is ready 2 days before joining",
        ],
    },
}
PRIORITY = ["leave_exception", "data_change", "hiring", "onboarding"]


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

@dataclass
class HRAnalysis:
    request: str
    rtype: str                      # key of TYPES or "unclear"
    verdict: str                    # READY | BLOCKED
    checks: list[Check]
    pii: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return TYPES[self.rtype]["label"] if self.rtype in TYPES else "Unclear request"

    @property
    def missing(self) -> list[Check]:
        return [c for c in self.checks if c.status == "missing"]

    @property
    def score(self) -> float:
        return sum(c.status != "missing" for c in self.checks) / len(self.checks)

    def check(self, key: str) -> Check:
        return next(c for c in self.checks if c.key == key)


def classify(text: str) -> str:
    scores = {k: len(TYPES[k]["keywords"].findall(text)) for k in PRIORITY}
    best = max(PRIORITY, key=lambda k: (scores[k], -PRIORITY.index(k)))
    return best if scores[best] > 0 else "unclear"


def analyze_hr(text: str, has_attachments: bool = False) -> HRAnalysis:
    text = (text or "").strip()
    _, pii = mask_pii(text)
    rtype = classify(text)
    if rtype == "unclear":
        chk = Check("type", "Request type identified", "missing", "",
                    "Type: is this a hiring request, a leave exception, an employee data change, "
                    "or a new-joiner onboarding?")
        return HRAnalysis(text, "unclear", "BLOCKED", [chk], pii)

    checks: list[Check] = []
    for key, label, finder, question in TYPES[rtype]["fields"]:
        ev = finder(text)
        if not ev and key == "proof" and has_attachments:
            ev = "attachment provided"
        checks.append(Check(key, label, "present" if ev else "missing", ev, "" if ev else question))
    verdict = "BLOCKED" if any(c.status == "missing" for c in checks) else "READY"
    return HRAnalysis(text, rtype, verdict, checks, pii)


# --------------------------------------------------------------------------- #
# Follow-up + brief
# --------------------------------------------------------------------------- #

def build_hr_followup(a: HRAnalysis, requester_name: str = "", sender_name: str = "") -> str:
    hi = f"Hi {requester_name.strip()}," if requester_name.strip() else "Hi,"
    sign = sender_name.strip() or "[Your name]"
    subject = f"Re: {a.label} — {'a few details needed' if a.missing else 'received'}"

    if not a.missing:
        return (f"Subject: {subject}\n\n{hi}\n\n"
                "Thanks — I have everything needed. I'll send the summary to the approver and "
                "update you once it is approved.\n\n"
                f"Thanks,\n{sign}\n")

    n = len(a.missing)
    bullets = "\n".join(f"- {c.question}" for c in a.missing)
    note = ""
    if a.rtype == "data_change" or a.pii:
        note = ("\nFor your security, please don't send ID numbers or bank details by email or chat "
                "— upload them through the HR portal.\n")
    return (
        f"Subject: {subject}\n\n{hi}\n\n"
        f"Thanks for the request. To process it, I need just {n} thing{'s' if n > 1 else ''}:\n\n"
        f"{bullets}\n{note}\n"
        "Once I have these, I'll send it for approval.\n\n"
        f"Thanks,\n{sign}\n"
    )


def build_hr_brief(a: HRAnalysis, mask: bool = True) -> str:
    n = len(a.missing)
    status = ("✅ READY FOR APPROVAL" if a.verdict == "READY"
              else f"⛔ BLOCKED — {n} item{'s' if n != 1 else ''} outstanding")
    info = TYPES.get(a.rtype, {})
    sens = info.get("sensitivity", "Unknown")
    approver = info.get("approver", "To be decided once the request type is known")

    rows = "\n".join(
        f"| {c.label} | {'✅ ' + c.evidence if c.status == 'present' else '❌ _missing_'} |"
        for c in a.checks)
    if a.rtype == "unclear":
        rows = "| Request type | ❌ _missing_ |"
    openq = "\n".join(f"- {c.question}" for c in a.missing) or "- None."
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(info.get("steps", ["Identify the request type first"]), 1))
    pii_txt = (", ".join(f"{v}× {k}" for k, v in a.pii.items()) if a.pii else "none detected")

    brief = f"""# HR Request Brief — {a.label}

**Status:** {status}
**Sensitivity:** {sens} · **Completeness:** {round(a.score * 100)}% · **Draft:** {_dt.date.today().isoformat()}

## 1. Request
> {_short(a.request, 400)}

## 2. Details captured
| Field | Captured |
|---|---|
{rows}

## 3. Open questions
{openq}

## 4. Controls
- **Personal data detected:** {pii_txt}{' — masked in this brief and before any LLM call' if mask else ' — shown unmasked (local view only)'}
- **Human approval required before routing:** {approver}
- **Nothing is changed in any HR system by this tool.** It only drafts the brief and the reply.
- **Audit log:** every analysis, approval and rejection is recorded (masked).

## 5. Proposed handling
{steps}
"""
    return mask_pii(brief)[0] if mask else brief
