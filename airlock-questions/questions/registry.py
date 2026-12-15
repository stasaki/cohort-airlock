"""The cohort registry (one JSON file), where its source files are, and their hashes.

The registry names its sources (e.g. "cross": "cross.rds") and panels; the site says where the files are: by default each
registry file name inside QUESTIONS_SOURCE_DIR, or QUESTIONS_SOURCE_FILES="cross=release_2026.rds,long=...",
paths relative to QUESTIONS_SOURCE_DIR. Every file must be inside the data folder.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from airlock_core.guard import UserError

HASH_CHUNK = 1 << 20


class Registry:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.raw = self.path.read_bytes()
        self.data = json.loads(self.raw)
        self.registry_hash = hashlib.sha256(self.raw).hexdigest()  # the engine computes the same
        self.version = self.data["cohort"]["registry_version"]

    def panels(self) -> dict:
        return self.data.get("panels") or {}

    def file_order(self) -> list[str]:
        """The sources, then the panels: the order of the files in the data hash."""
        return [*self.data["sources"], *self.panels()]

    def source_keys(self) -> list[str]:
        return sorted({s["key"] for s in [*self.data["sources"].values(), *self.panels().values()]})

    def source_files(self, data_root: Path, source_dir: Path, mapping: str = "") -> dict[str, Path]:
        """Each source's and panel's file, from mapping ("id=relative path,...") or the registry's file name."""
        names = {k: v["file"] for k, v in [*self.data["sources"].items(), *self.panels().items()]}
        for part in (p.strip() for p in mapping.split(",") if p.strip()):
            sid, sep, rel = part.partition("=")
            if not sep or sid.strip() not in names:
                raise UserError(f"QUESTIONS_SOURCE_FILES names an unknown source: {sid.strip()!r}.")
            names[sid.strip()] = rel.strip()
        root = Path(data_root).resolve()
        files = {}
        for sid, rel in names.items():
            f = (Path(source_dir) / rel).resolve()
            if root not in f.parents:
                raise UserError(f"The file of source {sid!r} is outside the data folder.")
            if not f.is_file():
                raise UserError(f"The file of source {sid!r} was not found ({Path(rel).name}).")
            files[sid] = f
        return files

    def describe(self) -> dict:
        """The registry for describe_registry: what can be asked, with no data."""
        d = self.data

        def derivation(v):
            der = v["derivation"]
            out = {"kind": der["kind"]}
            for key in ("levels", "event", "censor", "at_risk_at_baseline"):
                if key in der:
                    out[key] = der[key]
            return out

        return {
            "cohort": d["cohort"],
            "registry_hash": self.registry_hash,
            "variables": {k: {"label": v["label"], "roles": v["roles"], "type": v["type"],
                              **({"contrast": v["contrast"]} if "contrast" in v else {}),
                              "derivation": derivation(v)} for k, v in d["variables"].items()},
            "outcomes": {k: {"model": o["model"], "effect_scale": o["effect_scale"],
                             "covariate_sets": o["covariate_sets"],
                             **({"population_note": o["population_note"]} if "population_note" in o else {})}
                         for k, o in d["outcomes"].items()},
            "populations": {k: p["label"] for k, p in d["populations"].items()},
            "modifiers": {k: {"variable": m["variable"], "reference": m["reference"], "other": m["other"]}
                          for k, m in d["modifiers"].items()},
            **({"panels": {k: {"label": p["label"], "features": p["features"], "contrast": p["contrast"],
                               "as_exposure": f"x = \"{k}:<feature>\" with any outcome; \"{k}:*\" in run_scan",
                               "as_outcome": {"model": p["outcome"]["model"],
                                              "effect_scale": p["outcome"]["effect_scale"],
                                              "covariate_sets": p["outcome"]["covariate_sets"]}}
                           for k, p in self.panels().items()}} if self.panels() else {}),
        }


# (path, device, inode, size, mtime, ctime) -> sha256: a file is hashed once per version
_hashes: dict[tuple, str] = {}


def file_sha256(p: Path) -> str:
    st = p.stat()
    key = (str(p), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if key not in _hashes:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while chunk := f.read(HASH_CHUNK):
                h.update(chunk)
        if len(_hashes) > 1024:
            _hashes.clear()
        _hashes[key] = h.hexdigest()
    return _hashes[key]


def data_hash(files: dict[str, Path], order: list[str]) -> str:
    """The data identity the engine writes into each row: the SHA-256 of each source file, in registry order."""
    return ";".join(file_sha256(files[s]) for s in order)
