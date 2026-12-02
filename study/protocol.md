# User study protocol: answer quality with non-SQL users

**Goal (plan §5):** 5–8 participants who do not write SQL. Targets: task success ≥ 80% and a mean rating ≥ 4.0/5.

## Participants
- 5–8 people with no SQL experience (business, operations, finance, students from non-CS programmes).
- Screening question: "Have you ever written a database query (SQL)?" Only "no" proceeds.
- Record only a pseudonymous ID (P01, P02, ...). Collect no names or e-mails in the study files.

## Setup (per session, ~30 minutes)
1. `make app`. In the sidebar, switch on **User study mode** and enter the participant ID.
2. Read the consent text (`study/questionnaire.md`, part A) aloud and get verbal consent.
3. Two-minute demo with a practice question that is not a task ("How many warehouses do we have?").

## Tasks
- The 10 tasks in `study/tasks.csv`, in a different order for each participant (rotate the start: P01 starts
  at T1, P02 at T2, ...). Select the task in the sidebar, read the scenario aloud and hand over the keyboard.
- Participants phrase the question themselves. They may rephrase, ask follow-ups or answer clarifying questions.
- They stop when they believe they have the answer, or give up (max 4 minutes per task).
- After each task they fill in the two in-app questions: "Did you get the answer you needed?" (yes / partly / no)
  and "How useful was the answer?" (1–5). The app logs these with the conversation, the SQL and the timing.
- The experimenter does not help with wording. If the participant asks, the only allowed prompt is "Try asking it differently."

## Measures
- **Task success (primary):** the last answer shown for the task matches the task's gold result
  (checked automatically by `python -m eval.user_study`, which re-runs the logged SQL against the gold SQL with
  the same scorer as the benchmark), and the participant said "yes" or "partly". Report both the verified rate
  and the self-reported rate.
- **Rating:** mean of the 1–5 usefulness ratings per participant, then over participants.
- **Effort:** turns per task and time per task (from task start to rating).
- **After the session:** the SUS-style questions in `study/questionnaire.md`, part C.

## Analysis
`python -m eval.user_study` reads `results/user_study/log.jsonl` and writes `results/user_study/summary.md`.
Report per-task success, so failing tasks point at a component (retrieval, SQL generation, explanation).
With n = 5–8 the confidence intervals are wide; report them (Wilson) and do not over-interpret differences.
