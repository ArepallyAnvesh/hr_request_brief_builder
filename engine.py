"""
Rule-based readiness engine for client requests.

No LLM and no network needed: everything here is deterministic regex/keyword
logic, so the tool works reliably without any API key. An optional LLM can
polish the *wording* of the outputs (see llm.py) but never decides readiness.

Public API
----------
analyze(text, has_attachments=False) -> Analysis
build_followup(analysis, client_name="", sender_name="") -> str
build_brief(analysis, attachments=None) -> str
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

KNOWN_SYSTEMS = [
    "Workday", "SAP SuccessFactors", "SuccessFactors", "BambooHR", "ADP",
    "Darwinbox", "Keka", "Zoho People", "Zoho", "Oracle HCM", "UKG", "Namely",
    "Gusto", "Rippling", "Greenhouse", "Lever", "Okta", "Slack",
    "Microsoft Teams", "Teams", "SharePoint", "Confluence", "Jira",
    "ServiceNow", "Zendesk", "Freshdesk", "Salesforce", "HubSpot", "Notion",
    "Google Drive", "Google Sheets", "Gmail", "Outlook", "Azure", "AWS",
    "Snowflake", "Postgres", "MySQL", "Excel",
]

CHANNELS = {"Slack", "Microsoft Teams", "Teams", "Outlook", "Gmail"}

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10}

_DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_MONTHS = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|"
           r"july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
           r"dec(?:ember)?)")

DATE_RE = re.compile(
    rf"\b(?:today|tonight|tomorrow|eod|eow|"
    rf"end of (?:the )?(?:day|week|month|quarter)|"
    rf"next (?:week|month|{_DAYS})|this (?:week|{_DAYS})|{_DAYS}|"
    rf"{_MONTHS}\.? \d{{1,2}}(?:st|nd|rd|th)?|"
    rf"\d{{1,2}}(?:st|nd|rd|th)? (?:of )?{_MONTHS}|"
    rf"\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|q[1-4])\b",
    re.I,
)
URGENT_RE = re.compile(r"\b(asap|urgent(?:ly)?|immediately|right away|critical|emergency)\b", re.I)

NAME = r"[A-Z][a-z]+(?:\s[A-Z][a-z]+){0,2}"
TESTER_RES = [
    re.compile(rf"\b({NAME})\s+(?:will|to|can|shall)\s+(?:be\s+)?"
               r"(?:test|review|validate|verify|try|sign[- ]?off|approve|uat|pilot)\w*"),
    re.compile(rf"(?i:\b(?:tester|uat|reviewer|point of contact|poc|sponsor|owner)"
               rf"\s*(?:is|are|will be|:|-|–)\s*)({NAME}|\S+@\S+)"),
]
NOT_A_PERSON = {"the", "our", "we", "they", "it", "this", "that", "bot", "users",
                "client", "someone", "team", "hr", "it", "ops"}

_TEAMS = (r"(?:hr|it|finance|sales|support|legal|ops|operations|recruiting|"
          r"payroll|engineering|marketing|people)")
USERS_RE = re.compile(
    r"\b(employees?|new hires?|hrbps?|recruiters?|managers?|candidates?|"
    r"customers?|clients?|agents?|helpdesk|engineers?|students?|admins?|staff|"
    r"end[- ]users?|interns?|contractors?|leadership|everyone|all users|"
    rf"{_TEAMS}(?: ops)? team|hr ops)\b", re.I)

EXAMPLE_RE = re.compile(
    r"(for example|e\.g\.|such as|sample|example|attached|screenshot|"
    r"input\s*:|output\s*:|expected|should (?:say|answer|return|respond|reply)|"
    r"instead of|\"[^\"]{8,}\"|“[^”]{8,}”)", re.I)

ACCESS_RE = re.compile(
    r"\b(api|sso|oauth|token|credentials?|service account|sandbox|read[- ]only|"
    r"admin access|read access|csv export|export(?:s|ed)?|webhook|database|"
    r"connection string|vpn|repo|repository|logs?|hosted|test tenant|"
    r"we(?:'ll| will) (?:give|provide|share)|will be shared)\b", re.I)

WRITE_RE = re.compile(
    r"\b(creat\w*|updat\w*|edit\w*|modif\w*|delet\w*|remov\w*|writ\w*|send\w*|"
    r"notif\w*|submit\w*|assign\w*|provision\w*|"
    r"(?:open|file|raise)\w* a ticket)\b", re.I)
APPROVAL_RE = re.compile(
    r"(approv\w*|sign[- ]?off|human[- ]in[- ]the[- ]loop|confirm before|"
    r"review before|dry[- ]run|read[- ]only|only read|no write|must not)", re.I)

BUG_RE = re.compile(
    r"\b(fix|wrong|not working|isn'?t working|doesn'?t work|broken|bug\w*|"
    r"error\w*|incorrect|fail\w*|hallucinat\w*|instead of|outdated)\b", re.I)
COMPONENT_RE = re.compile(
    r"\b(bot|chatbot|app|workflow|agent|pipeline|dashboard|assistant|integration|"
    r"automation|tool|flow)\b", re.I)
BUILD_RE = re.compile(
    r"\b(build|create|make|develop|need an?|want an?|set up|automate|bot|tool|"
    r"dashboard|integrat\w*)\b", re.I)
PAIN_RE = re.compile(
    r"\b(because|so that|in order to|to (?:reduce|cut|save|speed|automate|avoid|"
    r"stop|help|let|allow|answer|handle)|currently|at the moment|right now|"
    r"today we|manual(?:ly)?|backlog|tickets?|repetitive|slow|too many|"
    r"bottleneck|pain|struggl\w+|spend(?:s|ing)?|hours?)\b", re.I)

COUNT_RE = re.compile(
    r"\b(\d+|" + "|".join(NUM_WORDS) + r")\s+(?:\w+\s+)?"
    r"(systems|tools|apps|platforms|sources|integrations)\b", re.I)


# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #

@dataclass
class Check:
    key: str
    label: str
    status: str          # "present" | "missing" | "assumed"
    evidence: str = ""   # what we found (or what we assumed)
    question: str = ""   # follow-up bullet if missing
    blocking: bool = True


@dataclass
class Analysis:
    request: str
    request_type: str                  # "build" | "bug" | "other"
    verdict: str                       # "READY" | "BLOCKED"
    checks: list[Check]
    details: dict = field(default_factory=dict)

    @property
    def missing(self) -> list[Check]:
        return [c for c in self.checks if c.status == "missing"]

    @property
    def score(self) -> float:
        ok = sum(1 for c in self.checks if c.status != "missing")
        return ok / len(self.checks)

    def check(self, key: str) -> Check:
        return next(c for c in self.checks if c.key == key)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _strip_quotes(text: str) -> str:
    """Remove quoted example text so words inside it are not read as intent."""
    text = re.sub(r"\"[^\"]*\"|“[^”]*”", " ", text)
    return re.sub(r"(?<!\w)'[^']{6,}'(?!\w)", " ", text)


def _snip(text: str, m: re.Match, after: int = 90) -> str:
    s = text[m.start(): m.end() + after].replace("\n", " ").strip()
    if m.end() + after < len(text) or len(s) > 110:
        s = s[:110].rsplit(" ", 1)[0].rstrip(",;:-") + "…"
    return s


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _find_systems(text: str) -> list[str]:
    found = []
    for name in sorted(KNOWN_SYSTEMS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", text, re.I):
            if not any(name.lower() in f.lower() for f in found):
                found.append(name)
    return sorted(found, key=lambda n: text.lower().find(n.lower()))


def _find_tester(text: str) -> str:
    for rx in TESTER_RES:
        for m in rx.finditer(text):
            name = m.group(1)
            first, last = name.split()[0].lower(), name.split()[-1].lower()
            if first in NOT_A_PERSON or last in {"team", "department", "group"}:
                continue
            return name
    return ""


def _classify(text: str) -> str:
    if BUG_RE.search(text) and COMPONENT_RE.search(text):
        return "bug"
    if BUILD_RE.search(text):
        return "build"
    return "other"


def _short(text: str, n: int = 70) -> str:
    t = re.sub(r"\s+", " ", text).strip().rstrip(".")
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0].rstrip(",;:-") + "…"


def _first_sentences(text: str, n: int = 2, maxlen: int = 320) -> str:
    parts = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip())
    out = " ".join(parts[:n])
    return out if len(out) <= maxlen else out[: maxlen - 1].rstrip() + "…"


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def analyze(text: str, has_attachments: bool = False) -> Analysis:
    text = (text or "").strip()
    rtype = _classify(text)
    words = len(text.split())
    systems = _find_systems(text)
    cm = COUNT_RE.search(text)
    claimed = 0
    if cm:
        raw = cm.group(1).lower()
        claimed = int(raw) if raw.isdigit() else NUM_WORDS[raw]
    unnamed = max(claimed - len(systems), 0) if claimed else 0

    scan = _strip_quotes(text)
    cue = re.search(r"\b(?:by|before|until|due|deadline|target|need(?:ed)?|demo|go-?live|launch)\b"
                    r"\W+(?:\w+\W+){0,3}?(" + DATE_RE.pattern + ")", scan, re.I)
    dm = cue or DATE_RE.search(scan)
    deadline = (cue.group(1) if cue else dm.group(0)) if dm else ""
    urgent = URGENT_RE.search(text)
    tester = _find_tester(text)
    um = USERS_RE.search(text)
    em = EXAMPLE_RE.search(text)
    am = ACCESS_RE.search(text)
    wm = WRITE_RE.search(scan)
    approval = APPROVAL_RE.search(scan)

    checks: list[Check] = []

    # 1. Clear problem ------------------------------------------------------
    if rtype == "bug":
        ok = bool(COMPONENT_RE.search(text) and BUG_RE.search(text))
        ev = _first_sentences(text, 1, 140) if ok else ""
        q = "Problem: which bot/flow is affected and what exactly goes wrong?"
    else:
        pm = PAIN_RE.search(text)
        ok = bool(pm) or words >= 25
        ev = _first_sentences(text, 1, 140) if ok else ""
        if systems:
            q = (f"Problem: what pain should this fix for {_join(systems)}, "
                 "and what should v1 do first?")
        else:
            q = "Problem: what pain should this fix, and what should v1 do first?"
    checks.append(Check("problem", "Clear problem", "present" if ok else "missing", ev, "" if ok else q))

    # 2. Users --------------------------------------------------------------
    checks.append(Check(
        "users", "Users / audience",
        "present" if um else "missing", um.group(0) if um else "",
        "" if um else "Users: who will use it, and roughly how many?"))

    # 3. Examples -----------------------------------------------------------
    ex_ok = bool(em) or has_attachments
    if rtype == "bug":
        eq = "Examples: 2–3 questions it answered wrongly, with the answer you expected"
    else:
        eq = "Examples: 2–3 sample inputs with the output you'd expect (screenshots/files are fine)"
    checks.append(Check(
        "examples", "Sample input/output examples",
        "present" if ex_ok else "missing",
        "attachment provided" if (has_attachments and not em) else (_snip(text, em) if em else ""),
        "" if ex_ok else eq))

    # 4. System / API access ------------------------------------------------
    if am:
        acc_status, acc_ev, acc_q = "present", _snip(text, am, 60), ""
    else:
        acc_status, acc_ev = "missing", ""
        if systems and unnamed:
            acc_q = (f"Access: you mention {claimed} systems but name {_join(systems)} — "
                     "which are the rest, and how can we access each (API/SSO, sandbox, or export)?")
        elif systems:
            acc_q = (f"Access: how can we reach {_join(systems)} — API/SSO credentials, "
                     "a sandbox/test tenant, or data exports? (read-only is fine to start)")
        elif claimed:
            acc_q = (f"Access: which are the {claimed} systems, and how can we access each "
                     "(API/SSO, sandbox, or export)?")
        else:
            acc_q = "Access: which systems/data does this touch, and how do we get access?"
    checks.append(Check("access", "System / API access", acc_status, acc_ev, acc_q))

    # 5. Write-action approvals ---------------------------------------------
    if wm and not approval:
        verb = wm.group(0).lower()
        checks.append(Check(
            "writes", "Write-action approvals", "missing", f"write action mentioned: '{verb}'",
            f"Approvals: you mention it will '{verb}' — who must approve write actions "
            "before they run (or should v1 be read-only)?"))
    elif wm and approval:
        checks.append(Check("writes", "Write-action approvals", "present",
                            f"{wm.group(0).lower()} … {approval.group(0).lower()}"))
    elif approval:
        checks.append(Check("writes", "Write-action approvals", "present",
                            f"stated: {approval.group(0).lower()}"))
    else:
        checks.append(Check(
            "writes", "Write-action approvals", "assumed",
            "No write actions mentioned — assuming read-only for v1", blocking=False))

    # 6. Named tester -------------------------------------------------------
    if tester:
        checks.append(Check("tester", "Named tester", "present", tester))
    else:
        when = f" before {deadline}" if deadline else ""
        checks.append(Check(
            "tester", "Named tester", "missing", "",
            f"Testing: who on your side will test and sign off{when}? (a named person)"))

    # 7. Dates --------------------------------------------------------------
    if deadline:
        checks.append(Check("deadline", "Dates / deadline", "present", deadline))
    elif urgent:
        checks.append(Check(
            "deadline", "Dates / deadline", "missing", f"only '{urgent.group(0)}' given",
            f"Timing: you said {urgent.group(0).upper()} — what's the actual date, "
            "and is it a demo or go-live?"))
    else:
        checks.append(Check(
            "deadline", "Dates / deadline", "missing", "",
            "Timing: what's the target date, and is it a demo or go-live?"))

    blocked = any(c.status == "missing" and c.blocking for c in checks)
    return Analysis(
        request=text,
        request_type=rtype,
        verdict="BLOCKED" if blocked else "READY",
        checks=checks,
        details={
            "systems": systems,
            "claimed_systems": claimed,
            "deadline": deadline,
            "urgent": bool(urgent),
            "tester": tester,
            "users": um.group(0) if um else "",
            "write_verb": wm.group(0).lower() if wm else "",
        },
    )


# --------------------------------------------------------------------------- #
# Follow-up email
# --------------------------------------------------------------------------- #

def build_followup(a: Analysis, client_name: str = "", sender_name: str = "") -> str:
    hi = f"Hi {client_name}," if client_name.strip() else "Hi there,"
    sign = sender_name.strip() or "[Your name]"
    title = _short(a.request, 50) or "your request"

    if not a.missing:
        return (f"Subject: Re: {title}\n\n{hi}\n\n"
                "Thanks — this has everything I need to start. "
                "I'll share a one-page brief for your confirmation shortly.\n\n"
                f"Thanks,\n{sign}\n")

    n = len(a.missing)
    when = a.details.get("deadline")
    lead = (f"To hit {when}, I need just {n} thing{'s' if n > 1 else ''} from you:"
            if when else f"To get started, I need just {n} thing{'s' if n > 1 else ''} from you:")
    bullets = "\n".join(f"- {c.question}" for c in a.missing)
    return (
        f"Subject: Re: {title}\n\n"
        f"{hi}\n\n"
        f"Thanks for the details. {lead}\n\n"
        f"{bullets}\n\n"
        "Once I have these, I'll send a one-page brief for you to confirm and start building.\n\n"
        f"Thanks,\n{sign}\n"
    )


# --------------------------------------------------------------------------- #
# Solution brief (Markdown, one page)
# --------------------------------------------------------------------------- #

TBD = "_TBD — needed from client_"


def build_brief(a: Analysis, attachments: list[str] | None = None) -> str:
    d = a.details
    systems = d["systems"]
    c = {x.key: x for x in a.checks}
    n_missing = len(a.missing)
    status = ("✅ READY TO START" if a.verdict == "READY"
              else f"⛔ BLOCKED — {n_missing} item{'s' if n_missing != 1 else ''} outstanding")
    kind = {"build": "New build", "bug": "Fix / improvement", "other": "Request"}[a.request_type]

    # Problem
    if c["problem"].status == "present":
        problem = _first_sentences(a.request, 2)
    else:
        problem = f"{TBD}. Raw request: “{_short(a.request, 160)}”"

    # Systems & access
    sys_txt = _join(systems) if systems else TBD
    if a.details["claimed_systems"] and len(systems) < a.details["claimed_systems"]:
        sys_txt += f" (client mentions {a.details['claimed_systems']} systems; not all named)"
    access_txt = c["access"].evidence and f"stated — “{c['access'].evidence}”" or TBD

    # Examples
    ex = c["examples"]
    if ex.status == "present":
        ex_txt = ex.evidence
        if attachments:
            ex_txt += f" · files: {', '.join(attachments)}"
    else:
        ex_txt = TBD

    # Actions
    w = c["writes"]
    if w.status == "assumed":
        act = "Assumed **read-only** for v1. Any write action needs explicit approval first (to confirm)."
    elif w.status == "present":
        act = "Client stated an approval / read-only constraint on write actions; v1 will enforce it."
    else:
        act = (f"{TBD}. Write actions mentioned ({d['write_verb']}); approver not named. "
               "None will be enabled until confirmed.")

    # Timeline
    dl = d["deadline"] or (f"{TBD} (client said urgent)" if d["urgent"] else TBD)
    tester = d["tester"] or TBD

    # Approach
    n_sys = d["claimed_systems"] or len(systems)
    sources = [x for x in systems if x not in CHANNELS] or systems
    n_src = d["claimed_systems"] or len(sources)
    if a.request_type == "bug":
        steps = [
            "Reproduce with 3 failing examples → baseline",
            "Root-cause (data/knowledge source, retrieval, prompt, permissions)",
            "Fix + add a regression set from the examples",
            "Tester verifies fix; short change note",
        ]
    else:
        first = sources[0] if sources else "the highest-value system"
        steps = [
            f"v1 read-only prototype on one system ({first}) using the sample cases",
            "Test with named tester; fix gaps",
            (f"Extend to the remaining system{'s' if n_src > 2 else ''}" if n_src > 1
             else "Harden edge cases; add logging"),
            "Add approval-gated actions only if confirmed; handoff + README",
        ]
    approach = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))

    # Success criteria
    sc = ["All agreed sample cases produce the expected output",
          f"Signed off by {d['tester'] or 'a named tester (TBD)'}"]
    if a.request_type == "bug":
        sc.insert(0, "Reported wrong answers no longer reproduce")
    sc_txt = "\n".join(f"- {s}" for s in sc)

    # Open questions
    oq = "\n".join(f"- {q.question}" for q in a.missing) if a.missing else "- None — ready to start."

    # Risks
    risks = []
    if n_src > 2:
        risks.append(f"{n_src} systems → start with one, expand after sign-off")
    if d["urgent"] and not d["deadline"]:
        risks.append("Urgency without a date → scope may creep; agree a date first")
    if w.status == "assumed":
        risks.append("Read-only assumption unconfirmed")
    if a.missing:
        risks.append("Estimates are provisional until open questions are closed")
    risks_txt = "\n".join(f"- {r}" for r in risks) or "- None identified"

    return f"""# Solution Brief — {_short(a.request, 60)}

**Status:** {status}
**Type:** {kind} · **Readiness:** {round(a.score * 100)}% · **Draft:** {_dt.date.today().isoformat()}

## 1. Client request
> {_short(a.request, 400)}

## 2. Problem & goal
{problem}

## 3. Users
{d['users'] or TBD}

## 4. Systems & access
- **Systems:** {sys_txt}
- **Access:** {access_txt}

## 5. Examples (input → expected output)
{ex_txt}

## 6. Actions & approvals
{act}

## 7. Timeline & testing
- **Target date:** {dl}
- **Named tester:** {tester}

## 8. Open questions
{oq}

## 9. Proposed approach
{approach}

## 10. Success criteria
{sc_txt}

## 11. Risks & assumptions
{risks_txt}
"""
