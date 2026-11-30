"""Exact small-sample statistics for pass rates and paired per-task outcomes."""

import math
from collections import defaultdict

Z95 = 1.959963984540054
ALPHA = 0.05
# An exact two-sided sign test cannot reach p < 0.05 with fewer than six discordant tasks
# (2 * 0.5**5 = 0.0625), so a smaller task sample can never support a candidate.
MIN_TASKS = 6
RECOMMENDED_REPEATS = 3
SIGN_TEST = (
    "exact two-sided sign test on per-task outcomes "
    "(identical to the exact McNemar test when each task has one repeat)"
)


def wilson_interval(successes, total, z=Z95):
    """Wilson score interval for a binomial proportion; None without a sample."""
    if type(successes) is not int or type(total) is not int or not 0 <= successes <= total:
        raise ValueError("Successes must be an integer between zero and the sample size.")
    if total == 0:
        return None
    rate = successes / total
    scale = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / scale
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / scale
    # Rounding error must not push a bound past the observed rate at 0% or 100%.
    return min(rate, max(0.0, centre - half)), max(rate, min(1.0, centre + half))


def proportion(successes, total):
    """A rate with its sample size and Wilson 95% interval, ready for JSON."""
    interval = wilson_interval(successes, total)
    return {
        "successes": successes,
        "n": total,
        "rate": round(successes / total, 4) if total else None,
        "ci95": [round(value, 4) for value in interval] if interval else None,
    }


def sign_test(ahead, behind):
    """Exact two-sided binomial test that discordant pairs favour either side equally."""
    if type(ahead) is not int or type(behind) is not int or ahead < 0 or behind < 0:
        raise ValueError("Discordant counts must be nonnegative integers.")
    total = ahead + behind
    if not total:
        return 1.0
    tail = sum(math.comb(total, k) for k in range(min(ahead, behind) + 1))
    return min(1.0, 2 * tail / 2**total)


def paired_sign_test(advantages):
    """Test per-task candidate advantages; positive favours the candidate, zero is a tie.

    Tasks, not repeats, are the unit: repeats of one task are not independent samples.
    """
    values = list(advantages.values())
    ahead = sum(value > 0 for value in values)
    behind = sum(value < 0 for value in values)
    p_value = sign_test(ahead, behind)
    return {
        "method": SIGN_TEST,
        "tasks": len(values),
        "candidate_ahead": ahead,
        "baseline_ahead": behind,
        "tied": len(values) - ahead - behind,
        "p_value": round(p_value, 6),
        "alpha": ALPHA,
        "significant": p_value < ALPHA,
        "favours": "candidate" if ahead > behind else "baseline" if behind > ahead else "neither",
    }


def task_outcomes(rows, passed=lambda row: row["passed"]):
    """Pass counts per task across repeats; mixed outcomes on one task are flaky."""
    counts = defaultdict(lambda: [0, 0])
    for row in rows:
        counts[row["task"]][0] += bool(passed(row))
        counts[row["task"]][1] += 1
    return {
        task: {"passed": won, "repeats": total, "flaky": 0 < won < total}
        for task, (won, total) in sorted(counts.items())
    }


def flakiness(outcomes):
    """Share of repeated tasks whose repeats disagree; unmeasurable with one repeat."""
    repeated = [name for name, row in outcomes.items() if row["repeats"] >= 2]
    flaky = [name for name in repeated if outcomes[name]["flaky"]]
    return {
        "repeated_tasks": len(repeated),
        "flaky_tasks": flaky,
        "rate": round(len(flaky) / len(repeated), 4) if repeated else None,
    }
