"""Client Request → Solution Brief Builder (Streamlit).  Run: streamlit run app.py"""
import json
from pathlib import Path

import streamlit as st

from engine import analyze, build_brief, build_followup
from llm import PRESETS, polish

SAMPLES = json.loads((Path(__file__).parent / "sample_data" / "sample_requests.json").read_text(encoding="utf-8"))
ICON = {"present": "✅", "missing": "❌", "assumed": "⚠️"}

st.set_page_config(page_title="Request → Solution Brief", page_icon="📝", layout="wide")
st.title("📝 Client Request → Solution Brief Builder")
st.caption("Paste a client request. Get a Ready/Blocked verdict, a short follow-up, and an editable 1-page brief. "
           "Works fully offline — no API key needed.")

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Setup")
    client_name = st.text_input("Client name (optional)")
    sender_name = st.text_input("Your name (optional)")
    files = st.file_uploader("Client attachments (samples, screenshots)", accept_multiple_files=True)

    st.divider()
    use_llm = st.toggle("Polish wording with a free LLM (optional)", value=False)
    cfg = {}
    if use_llm:
        preset = st.selectbox("Provider", list(PRESETS))
        p = PRESETS[preset]
        cfg["base_url"] = st.text_input("Base URL", p["base_url"])
        cfg["model"] = st.text_input("Model", p["model"])
        cfg["api_key"] = st.text_input("API key", type="password") if p["needs_key"] else ""
        st.caption("The LLM only rewrites wording. Readiness is always decided by rules.")


def load_sample(text: str):
    st.session_state["request_text"] = text


# ---------------------------------------------------------------- input
left, right = st.columns([3, 2])
with left:
    st.text_area("Client request", key="request_text", height=170,
                 placeholder="e.g. Build an onboarding bot for our 5 HR systems by Friday")
with right:
    st.write("**Try a sample**")
    for s in SAMPLES:
        st.button(s["label"], key=s["id"], on_click=load_sample, args=(s["text"],), use_container_width=True)

if st.button("Analyze request", type="primary"):
    text = st.session_state.get("request_text", "").strip()
    if not text:
        st.warning("Paste a client request first.")
    else:
        a = analyze(text, has_attachments=bool(files))
        st.session_state["analysis"] = a
        st.session_state["followup_text"] = build_followup(a, client_name, sender_name)
        st.session_state["brief_text"] = build_brief(a, [f.name for f in files] if files else None)
        st.session_state["llm_msg"] = None

a = st.session_state.get("analysis")
if a:
    # -------------------------------------------------------------- verdict
    if a.verdict == "READY":
        st.success(f"✅ READY — all essentials present ({round(a.score * 100)}% readiness)")
    else:
        st.error(f"⛔ BLOCKED — {len(a.missing)} item(s) missing ({round(a.score * 100)}% readiness)")
    st.progress(a.score)

    t1, t2, t3 = st.tabs(["Readiness checklist", "Client follow-up", "Solution brief"])

    with t1:
        for c in a.checks:
            col1, col2, col3 = st.columns([2, 1, 4])
            col1.write(f"**{c.label}**")
            col2.write(f"{ICON[c.status]} {c.status}")
            col3.write(c.evidence if c.evidence else ("—" if c.status != "missing" else "not found in request"))
        if a.details["systems"]:
            st.info("Systems detected: " + ", ".join(a.details["systems"]))

    with t2:
        if not a.missing:
            st.write("Nothing to ask — the client already provided everything.")
        st.text_area("Edit the reply", key="followup_text", height=300)
        st.download_button("⬇ Download follow-up (.txt)", st.session_state["followup_text"],
                           file_name="followup_reply.txt", mime="text/plain")
        with st.expander("Copy-friendly view"):
            st.code(st.session_state["followup_text"], language=None)

    with t3:
        if use_llm and st.button("✨ Polish brief + follow-up with LLM"):
            msgs = []
            for key in ("brief_text", "followup_text"):
                new, err = polish(st.session_state[key], **cfg)
                if new:
                    st.session_state[key] = new
                else:
                    msgs.append(err)
            st.session_state["llm_msg"] = " ".join(msgs) or "Polished."
            st.rerun()
        if st.session_state.get("llm_msg"):
            st.info(st.session_state["llm_msg"])
        st.text_area("Edit the brief (Markdown)", key="brief_text", height=520)
        d1, d2 = st.columns(2)
        d1.download_button("⬇ Download brief (.md)", st.session_state["brief_text"],
                           file_name="solution_brief.md", mime="text/markdown")
        d2.download_button("⬇ Download brief (.txt)", st.session_state["brief_text"],
                           file_name="solution_brief.txt", mime="text/plain")
        with st.expander("Preview / copy"):
            st.markdown(st.session_state["brief_text"])
            st.code(st.session_state["brief_text"], language="markdown")
