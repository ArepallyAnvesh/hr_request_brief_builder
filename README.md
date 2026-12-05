# HR Request-to-Brief Builder

An internal tool for Forward Deployed Engineers and HR-ops teams. Paste an HR request and get:

1. **Request type + READY / BLOCKED verdict** (hiring, leave exception, employee data change, new-joiner onboarding)
2. **A short reply** asking the requester only for what is genuinely missing
3. **An editable 1-page brief** (copy or download as `.md` / `.txt`)
4. **A human approval gate and an audit log**: nothing is routed until a named person approves

It runs **fully offline with no API key**. An optional free LLM can polish wording, and it only ever sees masked text.

This extends the original *Client Request → Solution Brief Builder*, which is still included as `app_general.py`.

## Run (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py                      # HR version
streamlit run app_general.py              # original generic client-request version
python -m pytest -q                       # 44 tests
```

macOS/Linux: `source .venv/bin/activate` instead of the Activate.ps1 line.

## What each request type must contain

| Type | Required fields |
|---|---|
| Hiring | role, number of openings, location/work mode, salary band, hiring manager (named), target date, reason (backfill/new) |
| Leave exception | employee, leave type, dates, reason, why it is an exception (balance/policy), manager approval |
| Data change | employee, what changes, supporting document, employee request/approval, effective date |
| Onboarding | new joiner, joining date, role/team, manager (named), location, equipment & access |

Missing items are the only things the reply asks for. A request matching no type is BLOCKED with a single question: what type is this?

## Controls (the "trust" part)

- **PII masking** (`hr.py`): emails, Indian phone numbers, Aadhaar, PAN, employee IDs, salaries and account numbers become `[EMAIL]`, `[PHONE]`… before any LLM call, in the audit log, and (by default) in the brief. Readiness checks run on the raw text locally.
- **Human approval:** only READY requests can be approved, and only with a named approver. Blocked requests can't be approved.
- **Read-only:** the tool never writes to an HR system. It drafts text.
- **Audit log** (`audit.py`): append-only JSON lines in `data/audit_log.jsonl`: time, actor, action, type, verdict, missing fields, PII categories found, a hash and a masked excerpt. No raw personal data.
- **Security-aware replies:** data-change replies tell the requester to upload IDs and bank details through the HR portal, not email.
- **No scoring of people.** The tool never ranks or screens candidates (this avoids bias and AI-hiring-law risk).

## Folder layout

```
app.py                          HR Streamlit app
app_general.py                  original generic client-request app
hr.py                           types, field checks, PII masking, reply + brief
audit.py                        masked audit log
engine.py                       generic engine (also supplies date patterns)
llm.py                          optional LLM wording polish
sample_data/hr_requests.json    9 HR test requests with expected results
sample_data/sample_requests.json  6 generic test requests
tests/                          44 tests
```

## Limits (be upfront about these)

- Checks are keyword/regex based, so unusual phrasing can be missed, in either direction. Unnamed cases fall to BLOCKED, which is the safe side.
- **Names are not masked** (no reliable rule for them). Real deployments should add an NER or Presidio step.
- Masking patterns are India-oriented and may over-mask (a 12-digit account number is labelled Aadhaar) or miss unusual formats.
- Not legal advice. Whether processing employee data this way is allowed under India's DPDP Act depends on the company's legal basis and notices; check with counsel.
- The audit log is a local file, not tamper-proof storage.

## Write-up

**Problem breakdown.** HR requests fail for the same reason client requests do: they arrive incomplete. But the cost of a wrong guess is higher (money, personal data), so I added three things on top of the readiness checker: per-type required fields, masking of personal data, and an approval gate with an audit trail.

**Edge cases tested.** Vague requests of each type; fully specified requests; a risky data change with no proof or authorisation; an unclear request; requests containing email/phone/ID/PAN (checked that raw values never reach the brief, audit log or LLM text); attachments counting as proof; empty input.

**What I'd build next.** LLM-assisted extraction with schema validation (rules kept as the safety net); name detection via NER; routing approved briefs to a ticketing or HRIS API with scoped, read-only-first credentials; retention rules for the audit log; a regression set built from real (anonymised) requests.

## Demo script (2 minutes)

1. Sample 1 (vague hiring) → BLOCKED, five questions in the reply.
2. Sample 4 (leave, has PII) → READY; show the 🔒 banner and the masked brief; approve with your name.
3. Sample 6 (address change, no proof) → BLOCKED; show the reply's portal-upload warning.
4. Open the audit log: masked entries only.

## link of streamlit App
 link - https://arepallyanvesh-hr-request-brief-builder-app-rk7spt.streamlit.app/ 
