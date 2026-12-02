"""Ask questions from the terminal.

    python -m sda.cli "Which 5 products had the highest revenue last month?"
    python -m sda.cli            # interactive; follow-ups use the previous question as context
"""
from __future__ import annotations

import sys

from sda.service import build_pipeline, with_clarification


def show(trace: dict) -> None:
    print(f"\n[tables: {', '.join(trace['context_tables'])}]  [{trace['status']}, "
          f"{trace['retries']} retries, {trace['total_ms']:.0f} ms]")
    if trace.get("sql"):
        print("\nSQL:\n" + trace["sql"])
    if trace["status"] == "answered":
        print("\n" + " | ".join(trace["columns"]))
        for r in trace["rows"][:20]:
            print(" | ".join("" if v is None else str(v) for v in r))
        if trace["row_count"] > 20:
            print(f"... {trace['row_count']} rows")
        if trace.get("summary"):
            print("\n" + trace["summary"])
    elif trace["status"] == "clarify":
        print("\n? " + str(trace.get("message", "")))
    else:
        print("\n" + str(trace.get("message", "")))


def main() -> None:
    pipe = build_pipeline()
    if len(sys.argv) > 1:
        show(pipe.answer(" ".join(sys.argv[1:])))
        return
    history: list[dict] = []
    last: tuple[str, dict] | None = None
    while True:
        try:
            q = input("\nAsk> ").strip()
        except EOFError:
            break
        if not q:
            continue
        q = with_clarification(q, last)
        trace = pipe.answer(q, history=history)
        show(trace)
        last = (q, trace)
        if trace.get("sql"):
            history.append({"question": q, "sql": trace["sql"]})


if __name__ == "__main__":
    main()
