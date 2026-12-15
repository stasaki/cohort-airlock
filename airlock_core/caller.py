"""Who is calling: the project, identified by a bearer token.

An analysis airlock counts every question in a family owned by a project, so a caller must not be able to act
as another project. Each project gets its own random token, sent as the HTTP header "Authorization: Bearer
<token>". The token must not be written into the project folder or the agents' shared HOME, which agents of
other projects can read: lab.sh gives it to the project's agent containers as an environment variable, and the
MCP configuration only refers to that variable. The server keeps only the SHA-256 of each token, mapped to the
project, in a token file on the real-data side:

    # sha256-of-token  project
    3f2a...e1  project-a

The file is re-read when it changes. There is no person-level identity: a family is owned by a project.

    python -m airlock_core.caller add TOKEN_FILE PROJECT    # new token for PROJECT (replaces an old one),
                                                            # printed once; the file keeps only its hash
    python -m airlock_core.caller remove TOKEN_FILE PROJECT
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sys
from pathlib import Path

PROJECT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ProjectTokens:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._stat = None
        self._by_hash: dict[str, str] = {}

    def _load(self) -> None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self._stat, self._by_hash = None, {}
            return
        key = (st.st_ino, st.st_size, st.st_mtime_ns)
        if key == self._stat:
            return
        by_hash = {}
        for line in self.path.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.lstrip().startswith("#") and PROJECT_NAME.fullmatch(parts[1]):
                by_hash[parts[0].lower()] = parts[1]
        self._stat, self._by_hash = key, by_hash

    def project(self, authorization: str | None) -> str | None:
        """The project of an "Authorization: Bearer <token>" header value, or None (missing, malformed, unknown)."""
        if not authorization:
            return None
        scheme, _, token = authorization.strip().partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token:
            return None
        self._load()
        h = _hash(token)
        for known, project in self._by_hash.items():
            if hmac.compare_digest(known, h):
                return project
        return None


def add_project(path: Path | str, project: str) -> str:
    """A new token for project, replacing any earlier one. Returns the token; the file keeps only its hash."""
    if not PROJECT_NAME.fullmatch(project):
        raise ValueError("Project names are letters, digits, '.', '_' and '-' (up to 100 characters).")
    token = secrets.token_urlsafe(32)
    _rewrite(Path(path), project, f"{_hash(token)} {project}")
    return token


def remove_project(path: Path | str, project: str) -> None:
    _rewrite(Path(path), project, None)


def _rewrite(path: Path, project: str, new_line: str | None) -> None:
    lines = path.read_text().splitlines() if path.is_file() else ["# sha256-of-token  project"]
    keep = [l for l in lines if l.split()[1:2] != [project]]
    if new_line:
        keep.append(new_line)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(keep) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] not in ("add", "remove"):
        print(__doc__.split("\n\n")[-1], file=sys.stderr)
        return 2
    _, cmd, path, project = argv
    try:
        if cmd == "add":
            print(add_project(path, project))
        else:
            remove_project(path, project)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
