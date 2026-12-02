"""Chat UI:  streamlit run app/streamlit_app.py

Runs the frozen final configuration with summaries and clarifying questions. "User study mode" in the
sidebar logs every turn plus the participant's per-task rating to results/user_study/log.jsonl
(pseudonymous participant IDs only; see study/protocol.md).
"""
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from sda.config import settings  # noqa: E402
from sda.service import build_pipeline, with_clarification  # noqa: E402

STUDY_LOG = settings.results_dir / "user_study" / "log.jsonl"

st.set_page_config(page_title="Smart Database Assistant", layout="wide")
st.title("Smart Database Assistant")
st.caption("Ask a business question about the store's data. Read-only: nothing can be changed.")


@st.cache_resource
def pipeline():
    return build_pipeline()


@st.cache_data
def study_tasks():
    return list(csv.DictReader((ROOT / "study" / "tasks.csv").open()))


def log_event(event: dict) -> None:
    STUDY_LOG.parent.mkdir(parents=True, exist_ok=True)
    with STUDY_LOG.open("a") as f:
        f.write(json.dumps({"ts": time.time(), **event}, default=str) + "\n")


if "history" not in st.session_state:
    st.session_state.history = []          # list of (question, trace)

show_sql = st.sidebar.toggle("Show SQL", value=False)
show_trace = st.sidebar.toggle("Show retrieval details", value=False)
if st.sidebar.button("New conversation"):
    st.session_state.history = []

# ------------------------------------------------------------------ user study mode
study = st.sidebar.toggle("User study mode", value=False)
participant, task = None, None
if study:
    participant = st.sidebar.text_input("Participant ID (e.g. P01)").strip().upper() or None
    tasks = study_tasks()
    labels = [f"{t['task_id']}: {t['scenario'][:60]}..." for t in tasks]
    choice = st.sidebar.selectbox("Task", ["–"] + labels)
    if choice != "–":
        task = tasks[labels.index(choice)]
        if st.session_state.get("task_id") != task["task_id"]:
            st.session_state.task_id = task["task_id"]
            st.session_state.task_start = time.time()
            st.session_state.history = []
        st.info(f"**Task {task['task_id']}.** {task['scenario']}")
        with st.sidebar.form("rating", clear_on_submit=True):
            got = st.radio("Did you get the answer you needed?", ["yes", "partly", "no"], index=None)
            rating = st.slider("How useful was the answer?", 1, 5, 3)
            if st.form_submit_button("Finish task") and participant and got:
                log_event({"type": "rating", "participant": participant, "task_id": task["task_id"],
                           "got_answer": got, "rating": rating,
                           "seconds": round(time.time() - st.session_state.task_start, 1)})
                st.sidebar.success("Saved. Pick the next task.")


def render(trace):
    if trace["status"] == "answered":
        if trace.get("summary"):
            st.markdown(trace["summary"])
        df = pd.DataFrame(trace["rows"], columns=trace["columns"])
        st.dataframe(df, use_container_width=True)
        if trace.get("truncated"):
            st.caption(f"Showing the first {len(df)} rows.")
        num = df.select_dtypes("number").columns
        if 1 < len(df) <= 50 and len(num) >= 1 and len(df.columns) >= 2:
            label = [c for c in df.columns if c not in num]
            if label:
                st.bar_chart(df.set_index(label[0])[num[0]])
        if trace["row_count"] == 0:
            st.caption("The query ran but found no matching rows.")
    elif trace["status"] == "clarify":
        st.info(trace.get("message") or "Could you clarify your question?")
    else:
        st.warning(trace.get("message") or "I could not answer that question.")
    if show_sql and trace.get("sql"):
        st.code(trace["sql"], language="sql")
    if show_trace:
        st.json({k: trace.get(k) for k in ("context_tables", "retrieval", "retries", "widened",
                                           "input_tokens", "total_ms")})


for q, trace in st.session_state.history:
    with st.chat_message("user"):
        st.write(q)
    with st.chat_message("assistant"):
        render(trace)

if q := st.chat_input("e.g. Which 5 products had the highest revenue last month?"):
    with st.chat_message("user"):
        st.write(q)
    with st.chat_message("assistant"):
        hist = [{"question": hq, "sql": t["sql"]} for hq, t in st.session_state.history if t.get("sql")]
        previous = st.session_state.history[-1] if st.session_state.history else None
        asked = with_clarification(q, previous)
        try:
            with st.status("Preparing database and retrieval model…", expanded=True) as progress:
                pipe = pipeline()
                progress.update(label="Sending question to the language model…")
                trace = pipe.answer(asked, history=hist)
                progress.update(label="Finished processing question", state="complete", expanded=False)
            render(trace)
        except Exception as exc:
            st.error(f"The assistant could not complete this request: {exc}")
            st.caption("For details, check the terminal running `make app`.")
            st.exception(exc)
            st.stop()
    st.session_state.history.append((asked, trace))
    if study and participant and task:
        log_event({"type": "turn", "participant": participant, "task_id": task["task_id"], "question": q,
                   "asked": asked, "status": trace["status"], "sql": trace.get("sql"),
                   "row_count": trace.get("row_count"), "total_ms": trace.get("total_ms")})
