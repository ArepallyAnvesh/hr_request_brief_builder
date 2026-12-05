"""HR Request-to-Brief Builder (Streamlit).  Run: streamlit run app.py"""
import json
from pathlib import Path

import streamlit as st

from audit import LOG_PATH, log_event, read_log
from hr import analyze_hr, build_hr_brief, build_hr_followup, mask_pii
from llm import PRESETS, polish

SAMPLES = json.loads((Path(__file__).parent / "sample_data" / "hr_requests.json").read_text(encoding="utf-8"))
ICON = {"present": "✅", "missing": "❌", "assumed": "⚠️"}

st.set_page_config(page_title="HR Request → Brief", page_icon="🧾", layout="wide")
st.title("🧾 HR Request-to-Brief Builder")
st.caption("Paste an HR request (hiring, leave exception, data change, onboarding). Get a Ready/Blocked verdict, "
           "a short reply asking only for missing info, and an editable brief. Personal data is masked before any "
           "LLM call; approvals are logged. Works fully offline.")

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Setup")
    actor = st.text_input("Your name (for the audit log)", value=st.session_state.get("actor", ""))
    st.session_state["actor"] = actor
    requester = st.text_input("Requester name (for the reply greeting)")
    files = st.file_uploader("Attachments (e.g. proof documents)", accept_multiple_files=True)
    mask_on = st.toggle("Mask personal data in the brief", value=True,
                        help="Emails, phones, Aadhaar, PAN, employee IDs, salaries, account numbers. Names are not masked.")

    st.divider()
    use_llm = st.toggle("Polish wording with a free LLM (optional)", value=False)
    cfg = {}
    if use_llm:
        preset = st.selectbox("Provider", list(PRESETS))
        p = PRESETS[preset]
        cfg["base_url"] = st.text_input("Base URL", p["base_url"])
        cfg["model"] = st.text_input("Model", p["model"])
        cfg["api_key"] = st.text_input("API key", type="password") if p["needs_key"] else ""
        st.caption("Only the MASKED text is ever sent. The LLM rewrites wording; rules decide readiness.")


def load_sample(text: str):
    st.session_state["hr_text"] = text


# ---------------------------------------------------------------- input
left, right = st.columns([3, 2])
with left:
    st.text_area("HR request", key="hr_text", height=170,
                 placeholder="e.g. We need to hire a backend engineer urgently.")
with right:
    st.write("**Try a sample**")
    for s in SAMPLES:
        st.button(s["label"], key=s["id"], on_click=load_sample, args=(s["text"],), use_container_width=True)

if st.button("Analyze request", type="primary"):
    text = st.session_state.get("hr_text", "").strip()
    if not text:
        st.warning("Paste an HR request first.")
    else:
        a = analyze_hr(text, has_attachments=bool(files))
        st.session_state.update(
            analysis=a, decision=None,
            followup_text=build_hr_followup(a, requester, actor),
            brief_text=build_hr_brief(a, mask=mask_on),
            llm_msg=None)
        log_event("analyzed", a, actor)

a = st.session_state.get("analysis")
if a:
    st.subheader(a.label)
    if a.verdict == "READY":
        st.success(f"✅ READY FOR APPROVAL — all required details present ({round(a.score * 100)}% complete)")
    else:
        st.error(f"⛔ BLOCKED — {len(a.missing)} item(s) missing ({round(a.score * 100)}% complete)")
    st.progress(a.score)
    if a.pii:
        st.warning("🔒 Personal data detected: " + ", ".join(f"{v}× {k}" for k, v in a.pii.items())
                   + ". It is masked in the brief, the audit log and any LLM call.")

    t1, t2, t3, t4 = st.tabs(["Checklist", "Reply to requester", "Brief", "Approval & audit log"])

    with t1:
        for c in a.checks:
            c1, c2, c3 = st.columns([2, 1, 4])
            c1.write(f"**{c.label}**")
            c2.write(f"{ICON[c.status]} {c.status}")
            c3.write(c.evidence or ("not found in request" if c.status == "missing" else "—"))

    with t2:
        if not a.missing:
            st.write("Nothing to ask — the requester provided everything.")
        st.text_area("Edit the reply", key="followup_text", height=300)
        st.download_button("⬇ Download reply (.txt)", st.session_state["followup_text"],
                           file_name="hr_reply.txt", mime="text/plain")

    with t3:
        if use_llm and st.button("✨ Polish brief + reply with LLM (masked text only)"):
            msgs = []
            for key in ("brief_text", "followup_text"):
                new, err = polish(mask_pii(st.session_state[key])[0], **cfg)
                if new:
                    st.session_state[key] = new
                else:
                    msgs.append(err)
            st.session_state["llm_msg"] = " ".join(msgs) or "Polished (masked text)."
            st.rerun()
        if st.session_state.get("llm_msg"):
            st.info(st.session_state["llm_msg"])
        st.text_area("Edit the brief (Markdown)", key="brief_text", height=480)
        d1, d2 = st.columns(2)
        d1.download_button("⬇ Download brief (.md)", st.session_state["brief_text"],
                           file_name="hr_brief.md", mime="text/markdown")
        d2.download_button("⬇ Download brief (.txt)", st.session_state["brief_text"],
                           file_name="hr_brief.txt", mime="text/plain")
        with st.expander("Preview"):
            st.markdown(st.session_state["brief_text"])

    with t4:
        st.write("**Human approval gate.** This tool never changes an HR system. "
                 "A person must approve before the request is routed.")
        decision = st.session_state.get("decision")
        if a.verdict == "BLOCKED":
            st.info("Blocked requests can't be approved. Send the reply first, then re-analyze the updated request.")
            if st.button("Log: reply sent to requester"):
                log_event("followup_logged", a, actor)
                st.success("Logged.")
        elif decision:
            st.success(f"Decision recorded: **{decision}**")
        else:
            note = st.text_input("Approval note (optional)")
            b1, b2 = st.columns(2)
            if not actor.strip():
                st.warning("Enter your name in the sidebar so the decision is attributed.")
            if b1.button("✅ Approve & route", disabled=not actor.strip()):
                log_event("approved", a, actor, note)
                st.session_state["decision"] = "approved"
                st.rerun()
            if b2.button("🚫 Reject", disabled=not actor.strip()):
                log_event("rejected", a, actor, note)
                st.session_state["decision"] = "rejected"
                st.rerun()

        st.divider()
        st.write("**Audit log** (masked; newest first)")
        rows = read_log()[::-1]
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
            st.download_button("⬇ Download audit log (.jsonl)", LOG_PATH.read_text(encoding="utf-8"),
                               file_name="audit_log.jsonl")
        else:
            st.caption("No entries yet.")
