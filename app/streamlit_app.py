"""Minimal chat UI:  streamlit run app/streamlit_app.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from sda.service import build_pipeline  # noqa: E402

st.set_page_config(page_title="Smart Database Assistant", layout="wide")
st.title("Smart Database Assistant")
st.caption("Ask a business question about the store's data. Read-only: nothing can be changed.")


@st.cache_resource
def pipeline():
    return build_pipeline()


if "history" not in st.session_state:
    st.session_state.history = []          # list of (question, trace)

show_sql = st.sidebar.toggle("Show SQL", value=False)
show_trace = st.sidebar.toggle("Show retrieval details", value=False)
if st.sidebar.button("New conversation"):
    st.session_state.history = []


def render(trace):
    if trace["status"] == "answered":
        if trace.get("summary"):
            st.markdown(trace["summary"])
        df = pd.DataFrame(trace["rows"], columns=trace["columns"])
        st.dataframe(df, use_container_width=True)
        num = df.select_dtypes("number").columns
        if 1 < len(df) <= 50 and len(num) >= 1 and len(df.columns) >= 2:
            label = [c for c in df.columns if c not in num]
            if label:
                st.bar_chart(df.set_index(label[0])[num[0]])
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
    with st.chat_message("assistant"), st.spinner("Thinking..."):
        hist = [{"question": hq, "sql": t["sql"]} for hq, t in st.session_state.history if t.get("sql")]
        trace = pipeline().answer(q, history=hist)
        render(trace)
    st.session_state.history.append((q, trace))
