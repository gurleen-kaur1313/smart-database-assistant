"""Statistics for the final evaluation (pure Python, no SciPy needed).

* wilson(k, n)            95% Wilson score interval for a proportion (accuracy on n questions)
* bootstrap_mean_ci(xs)   percentile bootstrap CI of a mean (e.g. accuracy averaged over repeats)
* mcnemar(a, b)           exact two-sided McNemar test for two systems on the SAME questions
                          (only questions where they disagree carry information)
* repeat_summary(runs)    mean, sample SD and range of a metric over repeated runs
* cohen_kappa(x, y)       agreement of two annotators (error-category labels)
"""
from __future__ import annotations

import math
import random
from collections import Counter


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def bootstrap_mean_ci(xs: list[float], b: int = 4000, seed: int = 0, alpha: float = 0.05) -> tuple[float, float]:
    if not xs:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(xs[rng.randrange(n)] for _ in range(n)) / n for _ in range(b))
    return means[int(alpha / 2 * b)], means[int((1 - alpha / 2) * b) - 1]


def _binom_two_sided(k: int, n: int) -> float:
    """Exact two-sided binomial test p-value for k successes in n trials with p = 0.5."""
    if n == 0:
        return 1.0
    pk = [math.comb(n, i) / 2 ** n for i in range(n + 1)]
    obs = pk[k]
    return min(1.0, sum(p for p in pk if p <= obs * (1 + 1e-9)))


def mcnemar(a: dict[str, bool], b: dict[str, bool]) -> dict:
    """a, b: question id -> correct. Returns counts of discordant pairs and the exact p-value."""
    ids = sorted(set(a) & set(b))
    only_a = sum(1 for i in ids if a[i] and not b[i])
    only_b = sum(1 for i in ids if b[i] and not a[i])
    return {"n": len(ids), "only_a": only_a, "only_b": only_b,
            "p_value": _binom_two_sided(min(only_a, only_b), only_a + only_b)}


def repeat_summary(values: list[float]) -> dict:
    n = len(values)
    mean = sum(values) / n if n else float("nan")
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1)) if n > 1 else 0.0
    return {"repeats": n, "mean": mean, "sd": sd, "min": min(values) if values else None,
            "max": max(values) if values else None}


def cohen_kappa(x: list[str], y: list[str]) -> float:
    assert len(x) == len(y) and x, "need two equally long, non-empty label lists"
    n = len(x)
    po = sum(a == b for a, b in zip(x, y)) / n
    cx, cy = Counter(x), Counter(y)
    pe = sum(cx[k] * cy.get(k, 0) for k in cx) / (n * n)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def fmt_ci(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{100 * k / n:.1f}% [{100 * lo:.0f}–{100 * hi:.0f}]" if n else "–"
