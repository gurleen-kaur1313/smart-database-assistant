"""Execution-accuracy comparison between predicted and gold result sets.

Relaxed execution match (documented in the report):
  * values are normalised (Decimal/float rounded to 2 dp, dates/timestamps to ISO date,
    intervals to days, booleans/None kept, strings stripped);
  * every gold column must match some distinct predicted column (same multiset of values);
    extra predicted columns are allowed (users like extra context, e.g. a revenue column);
  * rows are then compared as a multiset (or as a list when order_matters).

Strict execution match (strict=True, reported next to the relaxed score): the prediction must have
exactly as many columns as the gold result (any column order, as in Spider's official metric);
values are normalised the same way.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from decimal import Decimal
from itertools import permutations


def norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float, Decimal)):
        return round(float(v), 2)
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return round(v.total_seconds() / 86400, 2)
    s = str(v).strip()
    if _MONTH.match(s):  # 'YYYY-MM' (TO_CHAR month) == first day of that month (date_trunc)
        return s + "-01"
    return s


_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _cols(rows, n):
    return [[r[i] for r in rows] for i in range(n)]


def results_match(gold_rows, pred_rows, order_matters: bool = False, strict: bool = False) -> bool:
    g = [tuple(norm(v) for v in r) for r in gold_rows]
    p = [tuple(norm(v) for v in r) for r in pred_rows]
    if len(g) != len(p):
        return False
    if not g:
        return True
    ng, np_ = len(g[0]), len(p[0])
    if np_ < ng or (strict and np_ != ng):
        return False
    gcols, pcols = _cols(g, ng), _cols(p, np_)
    gkeys = [Counter(c) for c in gcols]
    pkeys = [Counter(c) for c in pcols]
    candidates = [[j for j in range(np_) if pkeys[j] == gkeys[i]] for i in range(ng)]
    if any(not c for c in candidates):
        return False
    # try column assignments (tiny search: gold queries have <= 3 columns)
    for assign in _assignments(candidates):
        proj = [tuple(r[j] for j in assign) for r in p]
        if (proj == g) if order_matters else (Counter(proj) == Counter(g)):
            return True
    return False


def _assignments(candidates, limit=5000):
    n = 0
    def rec(i, used, acc):
        nonlocal n
        if n > limit:
            return
        if i == len(candidates):
            n += 1
            yield list(acc)
            return
        for j in candidates[i]:
            if j not in used:
                yield from rec(i + 1, used | {j}, acc + [j])
    yield from rec(0, frozenset(), [])


__all__ = ["results_match", "norm", "permutations"]
