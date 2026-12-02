# Vendored: official Spider evaluation (test-suite-sql-eval)

Source: https://github.com/taoyds/test-suite-sql-eval (master, fetched 2026-12-01), Apache License 2.0 (see LICENSE).
Files are unmodified. They are the official Spider metric: execution accuracy (test-suite accuracy
when the distilled test-suite databases are present) and exact set match, with Spider's hardness
levels (easy / medium / hard / extra).

Used by `eval/spider/official_eval.py`, which imports them with this directory on `sys.path`.
