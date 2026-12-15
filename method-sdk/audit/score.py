"""Score protocol 1 on the host. No verdict or threshold comes from the draft."""

import math
import statistics

N = 1000
# Central 99.9% binomial acceptance interval at alpha .05, and a DKW
# simultaneous band with tail probability .001 for the uniform CDF.
LIMITS = {"null_rejections": [29, 74], "max_cdf_distance": math.sqrt(math.log(2000) / (2 * N)),
          "min_power": .8, "max_abs_bias": .04, "coverage": [.91, .98],
          "reference_rtol": 1e-6, "reference_atol": 1e-10}


def target(profile, combination):
    # The order is checked against the pinned profile before any fit.
    return {"spearman": -.5 if combination == 3 else .5, "robust_linear": .5,
            "firth_logistic": .5, "mediation": .42, "natural_spline": None}[profile]


def p_value(row):
    if "p" in row:
        return row["p"]
    return math.erfc(abs(row["statistic"]) / math.sqrt(2))


def metrics(null, effect, truth):
    ps = sorted(map(p_value, null))
    count = sum(p < .05 for p in ps)
    distance = max(max(i / N - p, p - (i - 1) / N) for i, p in enumerate(ps, 1))
    power = sum(p_value(row) < .05 for row in effect) / N
    low, high = LIMITS["null_rejections"]
    checks = {"type_i": low <= count <= high, "uniformity": distance <= LIMITS["max_cdf_distance"],
              "power": power >= LIMITS["min_power"]}
    result = {"null_rejections": count, "cdf_distance": distance, "power": power,
              "target": truth, "checks": checks}
    if truth is not None:
        bias = statistics.fmean(row["effect"] - truth for row in effect)
        result["bias"] = bias
        checks["bias"] = abs(bias) <= LIMITS["max_abs_bias"]
        if "se" in effect[0]:
            coverage = sum(abs(r["effect"] - truth) <= 1.959964 * r["se"] for r in effect) / N
            result["coverage"] = coverage
            low, high = LIMITS["coverage"]
            checks["coverage"] = low <= coverage <= high
    return result


def read_row(lines, k, label, columns):
    cells = next(lines, "").split("\t")
    if cells[:2] != [str(k), label] or len(cells) != 2 + len(columns):
        raise ValueError("missing or malformed fit")
    row = dict(zip(columns, map(float, cells[2:])))
    if (not all(map(math.isfinite, row.values())) or not 0 <= row.get("p", 1) <= 1
            or row.get("se", 1) <= 0 or row.get("df", 1) <= 0):
        raise ValueError("invalid numerical result")
    return row


def score(profile, reference, candidate):
    refs, fits = iter(reference.splitlines()), iter(candidate.splitlines())
    header = next(refs, "")
    if not header or next(fits, "") != header:
        raise ValueError("inconsistent runtime or manifest")
    version, length, fields, runtime = header.split("\t")
    columns = fields.split(",")
    results = []
    for k in range(1, int(length) + 1):
        matches = True
        for label in ("reference", "reference_effect"):
            expected = read_row(refs, k, label, columns)
            actual = read_row(fits, k, label, columns)
            matches &= all(math.isclose(expected[c], actual[c], rel_tol=LIMITS["reference_rtol"],
                                        abs_tol=LIMITS["reference_atol"]) for c in columns)
        null, effect = [], []
        for i in range(1, N + 1):
            null.append(read_row(fits, k, f"null{i}", columns))
            effect.append(read_row(fits, k, f"effect{i}", columns))
        result = metrics(null, effect, target(profile, k))
        result["combination"] = k
        result["checks"]["reference"] = matches
        results.append(result)
    if not results or next(refs, None) is not None or next(fits, None) is not None:
        raise ValueError("unexpected simulation output")
    return {"version": version, "R": runtime, "output_fields": columns, "simulations_per_scenario": N,
            "limits": LIMITS, "results": results,
            "passed": all(all(r["checks"].values()) for r in results)}
