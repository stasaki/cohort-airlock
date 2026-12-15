"""The tools of airlock-questions and the release path of every result.

Release path of a result (run_question, run_scan and run_family, and the support counts of describe_question; in a
scan, each feature's rows go through steps 2-4 on their own):
1. the engine's rows at full precision, its internal counts and its own key scan (cell_hits);
2. numbers formatted (airlock_core.cells.format_number), model messages sanitised again (sanitize_text);
3. airlock_core.release.check_rows: IDs, ID column names, numbers in text, digit runs, count thresholds, columns;
4. if it fails: withheld rows (every value empty, status "withheld", the reason category only);
5. the cache and the ledger;
6. the server returns the text through run_checked (final ID check, audit log).

Settings (environment): QUESTIONS_REGISTRY (required), QUESTIONS_SOURCE_DIR (default DATA_ROOT),
QUESTIONS_SOURCE_FILES ("source=file,..."; sources and panels; default the registry's file names),
QUESTIONS_STATE_DIR (default /state: ledger.sqlite, cache.sqlite), QUESTIONS_TIMEOUT (seconds, default 120),
QUESTIONS_SCAN_TIMEOUT (scans and run_family, default 1800), QUESTIONS_CACHE_DAYS (180), and
the airlock_core settings (PRIVACY_PROFILE, SAMPLE_ID_FILE, ID_COLUMNS, QUESTIONS_MIN_*, ...).
"""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from airlock_core import settings
from airlock_core.cells import format_number, sanitize_text, sig, sig_age
from airlock_core.guard import IdGuard, PrivacyRules, UserError, norm
from airlock_core.release import check_rows, withheld_rows
from questions import engine
from questions.cache import Cache, cache_key
from questions.ledger import FAMILY_NAME, Ledger
from questions.registry import Registry, data_hash

ENGINE_COLUMNS = ["x", "x_source", "x_type", "x_contrast", "y", "y_type", "model_type", "effect_scale", "s",
                  "estimand", "stratum", "covariates", "formula", "population", "n", "n_obs", "n_events", "x_sd",
                  "effect", "se", "ci_low", "ci_high", "p", "direction", "status", "status_detail", "family",
                  "n_tests", "fdr", "data_version", "data_hash", "code_hash", "run_date"]
ROW_COLUMNS = ENGINE_COLUMNS + ["spec_id", "registry_version", "released"]
COUNT_COLUMNS = ["n", "n_obs", "n_events", "direction", "n_tests"]
ESTIMATE_COLUMNS = ["x_sd", "effect", "se", "ci_low", "ci_high", "p", "fdr"]
VALUE_COLUMNS = COUNT_COLUMNS + ESTIMATE_COLUMNS
# What a withheld row keeps: which question it was and why it was withheld. Everything else is emptied, since the
# content that triggered the decision can be in any column (a label as well as a number).
WITHHELD_KEEPS = {"x", "y", "s", "model_type", "estimand", "status", "status_detail", "family", "data_version",
                  "data_hash", "code_hash", "run_date", "spec_id", "registry_version", "released"}
NO_DIGIT_RUN_CHECK = {"spec_id", "data_hash", "code_hash", "data_version"}  # hashes and file names
QUESTION_FIELDS = {"x", "y", "s", "population", "covariates", "method", "family"}
# The short form of a row (run_scan's top rows, run_family, get_ledger columns="compact").
COMPACT_COLUMNS = ["x", "y", "s", "estimand", "stratum", "n", "effect", "se", "p", "fdr", "status", "released"]
SCAN_TOP, SCAN_TOP_MAX = 20, 50

ENGINE_FAILURES = {
    "timeout": "The question took longer than the time limit and was stopped.",
    "data": "The engine could not read the cohort's data. The reason is in the server log.",
    "fit": "The engine could not answer this question. The reason is in the server log.",
}


@dataclass
class Config:
    registry: Path
    data_root: Path
    source_dir: Path
    source_files: str = ""
    state_dir: Path = Path("/state")
    timeout: float = 120.0
    cache_days: float = 180.0
    scan_timeout: float = 1800.0

    @classmethod
    def from_env(cls) -> "Config":
        registry = os.environ.get("QUESTIONS_REGISTRY", "").strip()
        if not registry:
            raise settings.MissingSetting(
                "QUESTIONS_REGISTRY is not set: the cohort's registry file (a container path, e.g. "
                "/app/registries/toy_v0.json or /data/meta/registry.json).")
        root = settings.data_root()
        try:
            timeout, days = float(os.environ.get("QUESTIONS_TIMEOUT", "120")), \
                float(os.environ.get("QUESTIONS_CACHE_DAYS", "180"))
            scan_timeout = float(os.environ.get("QUESTIONS_SCAN_TIMEOUT", "1800"))
        except ValueError:
            raise settings.SettingError("QUESTIONS_TIMEOUT, QUESTIONS_SCAN_TIMEOUT and QUESTIONS_CACHE_DAYS must be "
                                        "numbers.") from None
        return cls(registry=Path(registry), data_root=root,
                   source_dir=Path(os.environ.get("QUESTIONS_SOURCE_DIR", str(root))),
                   source_files=os.environ.get("QUESTIONS_SOURCE_FILES", ""),
                   state_dir=Path(os.environ.get("QUESTIONS_STATE_DIR", "/state")), timeout=timeout,
                   cache_days=days, scan_timeout=scan_timeout)


def _dump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False)


class Service:
    def __init__(self, config: Config, guard: IdGuard, *, engine_call: Callable = engine.call,
                 log: Callable[[str], None] | None = None):
        self.config = config
        self.guard = guard
        self.registry = Registry(config.registry)
        self.files = self.registry.source_files(config.data_root, config.source_dir, config.source_files)
        self.ledger = Ledger(config.state_dir / "ledger.sqlite")
        self.cache = Cache(config.state_dir / "cache.sqlite")
        self._engine_call = engine_call
        self._log = log or engine._stderr_log
        self._engine_hash: str | None = None
        try:
            self.cache.prune(self.data_hash(), config.cache_days)
        except OSError:
            pass  # the data is checked again on every question

    # ---------------------------------------------------------------- engine
    def _engine(self, mode: str, specs: list, rules: dict | None = None, *, timeout: float | None = None) -> dict:
        request = {"mode": mode, "registry": str(self.registry.path),
                   "source_files": {k: str(v) for k, v in self.files.items()}, "specs": specs,
                   "rules": rules or {}, "key_names": self.key_names()}
        try:
            return self._engine_call(request, timeout=timeout or self.config.timeout, log=self._log)
        except engine.EngineError as e:
            if e.category == "invalid_spec" and e.message:
                raise UserError(e.message) from None
            if e.category == "registry":
                raise UserError(f"The cohort registry is not valid: {e.message}") from None
            raise UserError(ENGINE_FAILURES.get(e.category, "The engine failed. The reason is in the server log.")) \
                from None

    def engine_hash(self) -> str:
        if self._engine_hash is None:
            self._engine_hash = self._engine("info", [])["engine"]["engine_hash"]
        return self._engine_hash

    def data_hash(self) -> str:
        return data_hash(self.files, self.registry.file_order())

    def key_names(self) -> list[str]:
        """ID column names that must not appear in a released cell: the registry's source keys and the site's
        ID_COLUMNS (names of 4 characters or more; shorter ones such as "id" are parts of ordinary words)."""
        return sorted(set(self.registry.source_keys()) | {c for c in settings.id_columns() if len(c) >= 4})

    # ---------------------------------------------------------------- questions
    @staticmethod
    def _question(spec) -> tuple[dict, str | None]:
        if not isinstance(spec, dict) or not all(isinstance(v, str) for v in spec.values()):
            raise UserError("A question is an object of strings, e.g. {\"x\": \"...\", \"y\": \"...\"}; "
                            "see describe_registry.")
        unknown = set(spec) - QUESTION_FIELDS
        if unknown:
            raise UserError(f"Unknown field: {', '.join(sorted(unknown))}. Fields: {', '.join(sorted(QUESTION_FIELDS))}.")
        q = {k: v for k, v in spec.items() if k != "family"}
        return q, spec.get("family")

    def canonical(self, q: dict) -> dict:
        r = self._engine("canonical", [q])["results"][0]
        if not r["ok"]:
            raise UserError(r.get("message") or "This question is not valid.")
        return r

    def family_id(self, project: str, name: str | None, *, required: bool = True) -> str | None:
        if not name:
            if required:
                raise UserError("run_question needs a family: a name for the set of questions this one belongs to "
                                "(multiple-testing correction is over the family). Use declare_family to fix the "
                                "set in advance.")
            return None
        owner, sep, short = name.rpartition("/")
        if sep and owner != project:
            raise UserError(f"Family {name!r} belongs to another project. Families are named <project>/<name>; "
                            f"yours are {project}/<name>.")
        if not FAMILY_NAME.fullmatch(short):
            raise UserError("A family name has letters, digits, '.', '_' and '-' (up to 100 characters).")
        return f"{project}/{short}"

    def _own_family(self, project: str, fid: str) -> dict:
        fam = self.ledger.family(fid)
        if fam is None:
            raise UserError(f"No family {fid}.")
        if fam["owner"] != project:
            raise UserError(f"Family {fid} belongs to another project.")
        return fam

    # ---------------------------------------------------------------- release
    def _format(self, rows: list[dict], spec_id: str, rules: dict) -> list[dict]:
        out = []
        for row in rows:
            r = {c: row.get(c) for c in ENGINE_COLUMNS}
            for c in COUNT_COLUMNS:
                r[c] = format_number(r[c], "count")
            for c in ESTIMATE_COLUMNS:
                r[c] = format_number(r[c], "estimate")
            r["status_detail"] = sanitize_text(r["status_detail"], rules["message_length"])
            r.update(spec_id=spec_id, registry_version=self.registry.version, released=None)
            out.append(r)
        return out

    def _check(self, rows: list[dict], counts: dict | None, rules: dict, extra_hits: dict | None, columns):
        return check_rows(rows, counts, columns=columns, guard=self.guard, rules=rules,
                          exempt=NO_DIGIT_RUN_CHECK, key_names=self.key_names(), extra_hits=extra_hits)

    def _release(self, result: dict, rules: dict) -> tuple[list[dict], list, str | None, dict]:
        rows = self._format(result["rows"], result["spec_id"], rules)
        p_full = [r.get("p") for r in result["rows"]]
        verdict = self._check(rows, result.get("counts"), rules, result.get("cell_hits"), ROW_COLUMNS)
        if verdict.passed:
            for r in rows:
                r["released"] = "yes"
            return rows, p_full, None, verdict.hits
        blank = [c for c in ROW_COLUMNS if c not in WITHHELD_KEEPS]
        rows = [{**r, "released": "withheld"} for r in withheld_rows(rows, verdict.reason, blank)]
        return rows, p_full, verdict.reason, verdict.hits

    def _with_family(self, fid: str, entry: dict) -> tuple[list[dict], int]:
        adjusted, n_tests = self.ledger.adjusted(fid)
        rows = []
        for i, r in enumerate(entry["rows"]):
            r = dict(r)
            if r["released"] == "yes":
                r["family"] = fid
                r["n_tests"] = format_number(n_tests, "count")
                a = adjusted.get((entry["seq"], i))
                r["fdr"] = None if a is None else format_number(a, "estimate")
            rows.append(r)
        return rows, n_tests

    # ---------------------------------------------------------------- tools
    def describe_registry(self) -> str:
        return _dump({**self.registry.describe(),
                      "question": {"fields": {"x": "a variable with the exposure role", "y": "an outcome",
                                              "s": "none or a modifier", "population": "a named population",
                                              "covariates": "default or a covariate set of y",
                                              "method": "default", "family": "the family name (run_question)"},
                                   "defaults": {"s": "none", "population": "all", "covariates": "default",
                                                "method": "default"}}})

    def describe_question(self, project: str, spec, extra: dict | None = None) -> str:
        q, family = self._question(spec)
        rules = settings.analysis_rules()
        r = self._engine("support", [q], rules, timeout=self._timeout(q))["results"][0]
        if not r["ok"]:
            raise UserError(r.get("message") or ENGINE_FAILURES["fit"])
        if extra is not None:
            extra["spec_id"] = r["spec_id"]
        model = r.get("model") or {}
        if "scan" in r:  # every feature of a panel: how many, and the range of their sample sizes
            support = {k: format_number(v, "count") for k, v in r["scan"].items()}
            row = {**support, "formula": model.get("formula"), "population": model.get("population")}
            verdict = self._check([row], None, rules, None, list(row))
        else:
            support = {c: format_number(r["counts"].get(c), "count") for c in ("n", "n_obs", "n_events")}
            row = {**support, "formula": model.get("formula"), "population": model.get("population")}
            verdict = self._check([row], r["counts"], rules, None, list(row))
        key = cache_key(r["spec_id"], self.data_hash(), self.engine_hash(), rules["rules_hash"])
        out = {"spec_id": r["spec_id"], "canonical": r["canonical"], "model": model,
               "support": support if verdict.passed else {"withheld": verdict.reason},
               "cached": self.cache.get(key) is not None}
        fid = self.family_id(project, family, required=False)
        if fid:
            fam = self.ledger.family(fid)
            if fam is not None and fam["owner"] == project:
                _, n_tests = self.ledger.adjusted(fid)
                out["family"] = {"id": fid, "mode": fam["mode"], "questions": len(self.ledger.entries(fid)),
                                 "n_tests": n_tests, "asked": self.ledger.entry(fid, r["spec_id"]) is not None,
                                 **({"declared": r["spec_id"] in self.ledger.declared(fid)}
                                    if fam["mode"] == "declared" else {})}
        return _dump(out)

    # ---------------------------------------------------------------- descriptions
    def describe_variable(self, project: str, variable: str, population: str = "all") -> str:
        if not isinstance(variable, str) or not variable:
            raise UserError("variable is a registry variable id or a panel feature (\"<panel>:<feature>\").")
        return _dump(self._describe({"variable": variable, "population": population or "all"}))

    def describe_panel(self, project: str, panel: str, population: str = "all") -> str:
        if not isinstance(panel, str) or not panel:
            raise UserError("panel is a panel id from describe_registry.")
        return _dump(self._describe({"panel": panel, "population": population or "all"}))

    def _age_max(self, variable: str | None) -> float | None:
        """The age limit when the variable (or the column it is derived from) is an age column of the privacy
        rules: its statistics above the limit are shown as one label (e.g. "90+")."""
        if not variable or variable not in self.registry.data["variables"]:
            return None
        age_max, cols = PrivacyRules(settings.privacy_rules_files()).age_columns()
        column = self.registry.data["variables"][variable]["derivation"].get("column", "")
        return age_max if norm(variable) in cols or (column and norm(column) in cols) else None

    def _describe(self, spec: dict) -> dict:
        """One description through the release rules: counts below the minimum cell size shown as "<min_cell"
        (with a second level hidden when only one would be, so it cannot be worked out from the total),
        distributions only from at least min_n_model values, 4 significant digits, no minimum or maximum, ages
        above the limit as one label."""
        rules = settings.analysis_rules()
        min_cell, min_n = rules["min_cell"], rules["min_n_model"]
        r = self._engine("describe", [spec], rules)["results"][0]
        if not r["ok"]:
            raise UserError(r.get("message") or "The engine could not describe this. The reason is in the "
                                                "server log.")
        age_max = self._age_max(spec.get("variable"))

        def dist(d: dict | None, age: float | None = None, least: int | None = None) -> dict:
            if not d or d.get("n", 0) < (min_n if least is None else least):
                return {"withheld": f"fewer than {min_n} values"}
            f = sig if age is None else (lambda x: sig_age(x, age))
            return {"n": d["n"], "mean": f(d["mean"]), "sd": sig(d["sd"]),
                    **{q: f(d[q]) for q in ("p5", "p25", "p50", "p75", "p95")}}

        def count(n: int) -> int | str:
            return n if n >= min_cell else f"<{min_cell}"

        out = {**spec, "population": r["population"], "n_population": r["n_population"]}
        if spec.get("variable") in self.registry.data["variables"]:
            v = self.registry.data["variables"][spec["variable"]]
            out.update(label=v["label"], type=v["type"])
        kind = r["kind"]
        if kind == "panel":
            out.update(n_features=r["n_features"], n_measured=count(r["n_measured"]),
                       # a distribution over features (counts of people), shown once enough people were measured
                       people_per_feature=dist(r["people_per_feature"], least=1) if r["n_measured"] >= min_n else
                       {"withheld": f"fewer than {min_n} people measured"},
                       missing_fraction=sig(r["missing_fraction"]) if r["n_measured"] >= min_n else None,
                       values=dist(r["values"]) if r["n_measured"] >= min_n else
                       {"withheld": f"fewer than {min_n} people measured"})
        elif kind == "continuous":
            out.update(n=r["values"]["n"], n_missing=r["n_missing"], distribution=dist(r["values"], age_max))
        elif kind == "levels":
            levels = [dict(x) for x in r["levels"]]
            hidden = [x for x in levels if x["n"] < min_cell]
            shown = sorted((x for x in levels if x["n"] >= min_cell), key=lambda x: x["n"])
            if len(hidden) == 1 and shown:
                hidden.append(shown[0])
            for x in levels:
                x["n"] = f"<{min_cell}" if x in hidden and x["n"] < min_cell else \
                    "hidden (so that a small level cannot be worked out)" if x in hidden else x["n"]
            out.update(n=r["n"], n_missing=r["n_missing"],
                       levels=levels if r["n"] >= min_n else {"withheld": f"fewer than {min_n} values"})
        elif kind == "slope":
            out.update(n=count(r["n"]), n_obs=r["n_obs"], n_two_or_more=count(r["n_two_or_more"]),
                       visits_per_person=dist(r["visits_per_person"]),
                       followup_years=dist(r["followup_years"]), values_at_visits=dist(r["values"]))
        elif kind == "time_to_event":
            out.update(n_at_risk=count(r["n"]), n_events=count(r["n_events"]),
                       followup_years=dist(r["followup_years"]))
        return out

    # ---------------------------------------------------------------- fitting and release
    @staticmethod
    def _is_scan(q: dict) -> bool:
        return any(isinstance(q.get(k), str) and q[k].endswith(":*") for k in ("x", "y"))

    def _timeout(self, q: dict) -> float:
        return self.config.scan_timeout if self._is_scan(q) else self.config.timeout

    def _release_any(self, result: dict, rules: dict) -> tuple[list[dict], list, str | None, dict]:
        """_release for one question; for a scan, each feature is released or withheld on its own."""
        if "parts" not in result:
            return self._release(result, rules)
        rows, p_full, reasons, hits = [], [], [], {}
        for part in result["parts"]:
            r, p, reason, h = self._release({**part, "spec_id": result["spec_id"]}, rules)
            rows += r
            p_full += p
            if reason:
                reasons.append(reason)
                hits[part["feature"]] = h
        reason = None
        if reasons:
            reason = (f"withheld for {len(reasons)} of {len(result['parts'])} features: "
                      + ", ".join(sorted(set(reasons))))
        return rows, p_full, reason, hits

    @staticmethod
    def _released(rows: list[dict]) -> str:
        states = {r["released"] for r in rows}
        return "yes" if states == {"yes"} else "withheld" if "yes" not in states else "partial"

    def _fit(self, qs: list[dict], canons: list[dict], rules: dict, *, timeout: float,
             extra: dict | None = None, keep_errors: bool = False) -> list[dict]:
        """Released rows for each question, from the cache or from one engine call for all that are not cached.
        Each answer: {rows, p_full, reason, cached} or, with keep_errors, {error} for a question that failed."""
        dhash = self.data_hash()
        answers: list[dict | None] = [None] * len(qs)
        todo = []
        for i, c in enumerate(canons):
            hit = self.cache.get(cache_key(c["spec_id"], dhash, self.engine_hash(), rules["rules_hash"]))
            if hit is None:
                todo.append(i)
            else:
                answers[i] = {"rows": hit["rows"], "p_full": hit["p_full"], "reason": hit["reason"], "cached": True}
        if todo:
            r = self._engine("run", [qs[i] for i in todo], rules, timeout=timeout)
            if r.get("data_hash") != dhash:  # the data changed while the questions ran
                raise UserError("The data changed while the question ran. Ask again.")
            for i, result in zip(todo, r["results"]):
                if not result["ok"]:
                    message = result.get("message") or ENGINE_FAILURES["fit"]
                    if not keep_errors:
                        raise UserError(message)
                    answers[i] = {"error": message}
                    continue
                rows, p_full, reason, hits = self._release_any(result, rules)
                if extra is not None and reason:
                    extra.setdefault("release_hits", {})[canons[i]["spec_id"]] = hits
                self.cache.put(cache_key(canons[i]["spec_id"], dhash, self.engine_hash(), rules["rules_hash"]),
                               spec_id=canons[i]["spec_id"], data_hash=dhash, engine_hash=self.engine_hash(),
                               rules_hash=rules["rules_hash"], rows=rows, p_full=p_full, reason=reason,
                               meta={"engine": r.get("engine", {}).get("engine_hash")})
                answers[i] = {"rows": rows, "p_full": p_full, "reason": reason, "cached": False}
        return answers

    def _record(self, project: str, fid: str, fam: dict | None, canon: dict, answer: dict) -> dict:
        """Add an answer to the family (creating an open family on first use); return the ledger entry."""
        with self.ledger.lock:
            if fam is None and self.ledger.family(fid) is None \
                    and not self.ledger.create_family(fid, project, "", "open"):
                if self.ledger.family(fid)["owner"] != project:
                    raise UserError(f"Family {fid} belongs to another project.")
            self.ledger.add_entry(fid, canon["spec_id"], canon["canonical"], project, self.data_hash(),
                                  answer["rows"], answer["p_full"], self._released(answer["rows"]))
            return self.ledger.entry(fid, canon["spec_id"])

    def _ask(self, project: str, spec, *, scan: bool, extra: dict | None) -> dict:
        """run_question and run_scan: the question's rows with the family's current fdr."""
        q, family = self._question(spec)
        if self._is_scan(q) != scan:
            raise UserError("x or y is a whole panel (\"<panel>:*\"): use run_scan." if not scan else
                            "run_scan needs x or y to be a whole panel, as \"<panel>:*\" (see describe_registry).")
        fid = self.family_id(project, family)
        fam = self.ledger.family(fid)
        if fam is not None and fam["owner"] != project:
            raise UserError(f"Family {fid} belongs to another project.")
        rules = settings.analysis_rules()
        canon = self.canonical(q)
        spec_id = canon["spec_id"]
        if extra is not None:
            extra.update(spec_id=spec_id, family=fid)
        if fam is not None and fam["mode"] == "declared" and spec_id not in self.ledger.declared(fid):
            raise UserError(f"This question is not among the questions declared for {fid}.")
        done = self.ledger.entry(fid, spec_id)
        if done is not None:
            if done["data_hash"] != self.data_hash():
                raise UserError(f"This question was answered in {fid} on another version of the data. "
                                "Ask it in a new family for the current data.")
            rows, n_tests = self._with_family(fid, done)
            if extra is not None:
                extra["released"] = done["released"]
            return {"spec_id": spec_id, "family": fid, "n_tests": n_tests, "repeated": True, "cached": True,
                    "rows": rows}
        answer = self._fit([q], [canon], rules, timeout=self._timeout(q), extra=extra)[0]
        entry = self._record(project, fid, fam, canon, answer)
        with self.ledger.lock:
            rows, n_tests = self._with_family(fid, entry)
        if extra is not None:
            extra["released"] = entry["released"]
        return {"spec_id": spec_id, "family": fid, "n_tests": n_tests, "repeated": False,
                "cached": answer["cached"], "rows": rows}

    # ---------------------------------------------------------------- tools
    def run_question(self, project: str, spec, extra: dict | None = None) -> str:
        return _dump(self._ask(project, spec, scan=False, extra=extra))

    def run_scan(self, project: str, spec, top: int = SCAN_TOP, extra: dict | None = None) -> str:
        out = self._ask(project, spec, scan=True, extra=extra)
        return _dump({k: v for k, v in out.items() if k != "rows"} | self._scan_summary(out["rows"], top))

    @staticmethod
    def _scan_summary(rows: list[dict], top: int) -> dict:
        """What a scan found: features by status, fdr < 0.05 by estimand and direction, the top rows by p."""
        if not isinstance(top, int) or not 0 <= top <= SCAN_TOP_MAX:
            raise UserError(f"top is a number from 0 to {SCAN_TOP_MAX}.")
        first: dict[str, dict] = {}
        for r in rows:
            label = r["x"] if ":" in (r["x"] or "") else r["y"]
            first.setdefault(label, r)
        status: dict[str, int] = {}
        for r in first.values():
            status[r["status"]] = status.get(r["status"], 0) + 1
        hits: dict[tuple, list[int]] = {}
        ok = [r for r in rows if r["released"] == "yes" and r["status"] == "ok" and r.get("p") is not None]
        for r in ok:
            if r.get("fdr") is not None and float(r["fdr"]) < 0.05:
                k = (r["estimand"], r.get("stratum"))
                hits.setdefault(k, [0, 0])[0 if float(r["effect"]) > 0 else 1] += 1
        best = sorted(ok, key=lambda r: float(r["p"]))[:top]
        return {"features": len(first), "status": status,
                "fdr_below_0.05": [{"estimand": e, "stratum": s, "positive": n[0], "negative": n[1]}
                                   for (e, s), n in hits.items()],
                "top": [{c: r.get(c) for c in COMPACT_COLUMNS} for r in best],
                "all_rows": "get_ledger with this family (format csv; fdr_below, top and columns filter it)"}

    def declare_family(self, project: str, family: str, purpose: str, specs) -> str:
        fid = self.family_id(project, family)
        if not isinstance(specs, list) or not specs:
            raise UserError("specs is a list of questions (without family).")
        questions = [self._question(s)[0] for s in specs]
        results = self._engine("canonical", questions)["results"]
        bad = [f"#{i + 1}: {r.get('message')}" for i, r in enumerate(results) if not r["ok"]]
        if bad:
            raise UserError("Not declared; invalid questions: " + "; ".join(bad))
        scans = [i for i, q in enumerate(questions) if self._is_scan(q)]
        n_features = {}
        if scans:  # a scan counts one test per feature: the panel's features are counted from its file
            support = self._engine("support", [questions[i] for i in scans], settings.analysis_rules(),
                                   timeout=self.config.scan_timeout)["results"]
            for i, r in zip(scans, support):
                if not r["ok"]:
                    raise UserError(f"Not declared; #{i + 1}: " + (r.get("message") or ENGINE_FAILURES["fit"]))
                n_features[i] = r["scan"]["n_features"]
        declared = []
        for i, (q, r) in enumerate(zip(questions, results)):
            c = r["canonical"]
            n_p = 0 if not c["applicable"] else (1 if c["s"] == "none" else 3) * n_features.get(i, 1)
            declared.append((r["spec_id"], n_p, c, q))
        unique = {d[0]: d for d in declared}
        if not self.ledger.create_family(fid, project, str(purpose or ""), "declared", list(unique.values())):
            raise UserError(f"Family {fid} exists already. Declare a new family.")
        return _dump({"family": fid, "mode": "declared", "purpose": purpose,
                      "questions": [{"spec_id": sid, "canonical": c} for sid, _, c, _ in unique.values()],
                      "n_tests": sum(d[1] for d in unique.values()),
                      "next": "run_family fits every declared question in one call"})

    def run_family(self, project: str, family: str, extra: dict | None = None) -> str:
        fid = self.family_id(project, family)
        fam = self._own_family(project, fid)
        if fam["mode"] != "declared":
            raise UserError(f"{fid} is an open family; run_family runs the questions of a declared family.")
        stored = self.ledger.declared_questions(fid)
        pending = [sid for sid in stored if self.ledger.entry(fid, sid) is None]
        if any(stored[sid] is None for sid in pending):
            raise UserError(f"{fid} was declared before run_family existed: ask its questions with run_question "
                            "or run_scan.")
        qs = [stored[sid] for sid in pending]
        canons = self._engine("canonical", qs)["results"] if qs else []
        if any(not c["ok"] or c["spec_id"] != sid for c, sid in zip(canons, pending)):
            raise UserError(f"The registry changed since {fid} was declared. Declare a new family.")
        rules = settings.analysis_rules()
        timeout = self.config.scan_timeout if qs else self.config.timeout
        answers = self._fit(qs, canons, rules, timeout=timeout, extra=extra, keep_errors=True) if qs else []
        errors = []
        for c, a in zip(canons, answers):
            if "error" in a:
                errors.append({"spec_id": c["spec_id"], "x": c["canonical"]["x"], "y": c["canonical"]["y"],
                               "error": a["error"]})
            else:
                self._record(project, fid, fam, c, a)
        out = []
        with self.ledger.lock:
            for c, a in zip(canons, answers):
                entry = self.ledger.entry(fid, c["spec_id"])
                if entry is None:
                    continue
                rows, _ = self._with_family(fid, entry)
                item = {"spec_id": c["spec_id"], "x": c["canonical"]["x"], "y": c["canonical"]["y"],
                        "s": c["canonical"]["s"], "population": c["canonical"]["population"]}
                if self._is_scan(c["canonical"]):
                    item["scan"] = self._scan_summary(rows, 5)
                else:
                    item["rows"] = [{k: r.get(k) for k in COMPACT_COLUMNS} for r in rows]
                out.append(item)
            _, n_tests = self.ledger.adjusted(fid)
        if extra is not None:
            extra.update(family=fid, ran=len(out))
        return _dump({"family": fid, "n_tests": n_tests, "ran": len(out),
                      "already_run": len(stored) - len(pending), "errors": errors, "questions": out})

    def _ledger_view(self, fid: str) -> dict:
        fam = self.ledger.family(fid)
        entries = []
        for e in self.ledger.entries(fid):
            rows, _ = self._with_family(fid, e)
            entries.append({"spec_id": e["spec_id"], "canonical": e["canonical"], "asked_at": e["created_at"],
                            "caller": e["caller"], "released": e["released"], "rows": rows})
        _, n_tests = self.ledger.adjusted(fid)
        view = {"family": fid, "mode": fam["mode"], "purpose": fam["purpose"], "created_at": fam["created_at"],
                "n_tests": n_tests, "entries": entries}
        if fam["mode"] == "declared":
            asked = {e["spec_id"] for e in entries}
            view["not_yet_asked"] = sorted(set(self.ledger.declared(fid)) - asked)
        return view

    @staticmethod
    def _csv(view: dict, columns: list[str] = ROW_COLUMNS) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["asked_at", *columns])
        for e in view["entries"]:
            for r in e["rows"]:
                w.writerow([e["asked_at"], *("" if r.get(c) is None else r.get(c) for c in columns)])
        return buf.getvalue()

    @staticmethod
    def _filter_view(view: dict, fdr_below: float | None, top: int | None, columns: list[str]) -> dict:
        """Only the released rows with fdr < fdr_below, and only the top rows by p over the family."""
        entries = view["entries"]
        if fdr_below is not None or top is not None:
            def keep(r):
                return fdr_below is None or (r.get("fdr") is not None and float(r["fdr"]) < fdr_below)
            pool = [(float(r["p"]), i, j) for i, e in enumerate(entries) for j, r in enumerate(e["rows"])
                    if r.get("released") == "yes" and r.get("p") is not None and keep(r)]
            chosen = {(i, j) for _, i, j in (sorted(pool)[:top] if top is not None else pool)}
            entries = [{**e, "rows": [r for j, r in enumerate(e["rows"]) if (i, j) in chosen]}
                       for i, e in enumerate(entries)]
            entries = [e for e in entries if e["rows"]]
        if columns is not ROW_COLUMNS:
            entries = [{**e, "rows": [{c: r.get(c) for c in columns} for r in e["rows"]]} for e in entries]
        return {**view, "entries": entries}

    def get_ledger(self, project: str, family: str | None = None, fmt: str = "table", *,
                   fdr_below: float | None = None, top: int | None = None, columns: str = "all") -> str:
        if not family:
            return _dump({"families": [{"id": f, **{k: v for k, v in self.ledger.family(f).items() if k != "id"}}
                                       for f in self.ledger.families_of(project)]})
        if fmt not in ("table", "csv"):
            raise UserError('format is "table" or "csv".')
        if columns not in ("all", "compact"):
            raise UserError('columns is "all" or "compact".')
        if fdr_below is not None and not (isinstance(fdr_below, (int, float)) and 0 < fdr_below <= 1):
            raise UserError("fdr_below is a number above 0 and at most 1.")
        if top is not None and not (isinstance(top, int) and top > 0):
            raise UserError("top is a positive whole number.")
        fid = self.family_id(project, family)
        self._own_family(project, fid)
        cols = ROW_COLUMNS if columns == "all" else COMPACT_COLUMNS
        view = self._filter_view(self._ledger_view(fid), fdr_below, top, cols)
        if fmt == "csv":
            return self._csv(view, cols)
        return _dump(view)

    def export_ledger(self, project: str, out_dir: Path, families: list[str] | None = None) -> list[str]:
        """Write each family of the project to out_dir/<name>.json and <name>.csv (lab.sh questions ledger).
        Every file passes the same final ID check as a tool's answer, or it is not written."""
        out_dir = Path(out_dir)
        fids = [self.family_id(project, f) for f in families] if families else self.ledger.families_of(project)
        report = []
        for fid in fids:
            self._own_family(project, fid)
            view = self._ledger_view(fid)
            texts = {".json": _dump(view), ".csv": self._csv(view)}
            if any(self.guard.text_has_id(t, strict=False) for t in texts.values()):
                report.append(f"{fid}: not written (it contains a string that looks like a sample ID)")
                continue
            out_dir.mkdir(parents=True, exist_ok=True)
            name = fid.split("/", 1)[1]
            for ext, text in texts.items():
                (out_dir / f"{name}{ext}").write_text(text)
            report.append(f"{fid}: {name}.json, {name}.csv ({len(view['entries'])} questions)")
        return report
