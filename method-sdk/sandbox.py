"""Snapshot the draft and run it without site settings or host mounts."""

import io
import re
import stat
import subprocess
import tarfile
from pathlib import Path

SDK = Path(__file__).resolve().parent
TEMPLATES = SDK / "templates"
IMAGE = "localhost/airlock-method-sdk:1"
DRAFTS = Path("method-drafts")


def snapshot(folder, action):
    """Send a small set of plain files via stdin. Never mount the working directory."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"expected a draft directory at {folder}")
    files = {"sdk.R": SDK / "sdk.R", "method.R": folder / "method.R",
             "manifest.yaml": folder / "manifest.yaml"}
    if action == "dev":
        files["example.R"] = folder / "example.R"
    else:
        tests = folder / "tests"
        if tests.is_symlink() or not tests.is_dir():
            raise ValueError("expected a tests directory")
        for path in sorted(tests.glob("*.R")):
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.R", path.name):
                raise ValueError(f"invalid test filename: {path.name}")
            files["tests/" + path.name] = path
        if len(files) == 3:
            raise ValueError("add at least one tests/*.R file")
    contents = {}
    for name, path in files.items():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"expected a regular, unlinked file: {path}")
        if sum(map(len, contents.values())) + info.st_size > 4 * 1024 * 1024:
            raise ValueError("draft exceeds 4 MiB")
        contents[name] = path.read_bytes()
    return contents


def package(files):
    data = io.BytesIO()
    with tarfile.open(mode="w", fileobj=data) as archive:
        for name, content in sorted(files.items()):
            item = tarfile.TarInfo(name)
            item.size = len(content)
            archive.addfile(item, io.BytesIO(content))
    return data.getvalue()


def build():
    subprocess.run(["podman", "build", "-t", IMAGE, str(SDK / "image")], check=True)


def ensure_image():
    probe = subprocess.run(["podman", "image", "exists", IMAGE])
    if probe.returncode == 1:
        build()
    else:
        probe.check_returncode()


def command(image, *args, timeout=120):
    return [
        "podman", "run", "--rm", "-i", "--pull=never", "--network=none", "--http-proxy=false",
        "--read-only", "--cap-drop=all", "--security-opt=no-new-privileges", "--user=65534:65534",
        f"--timeout={timeout}", "--pids-limit=128", "--memory=1g", "--env=HOME=/tmp", "--workdir=/tmp",
        image, "sh", "-ec", 'tar -xf - && exec Rscript --vanilla "$@"', "method", *args,
    ]
