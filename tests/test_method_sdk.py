"""Draft commands are independent of the site. Only repository fixtures run in host R."""

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "runner/lab.sh"
SDK = ROOT / "method-sdk"
TEMPLATES = sorted(p.name for p in (SDK / "templates").iterdir() if p.is_dir())


@pytest.fixture
def method(tmp_path):
    settings = tmp_path / "site.env"
    settings.write_text('echo "unexpected site access" >&2; exit 42\n')
    env = dict(os.environ, LAB_ENV=str(settings), PATH=f"{tmp_path}:{os.environ['PATH']}",
               AIRLOCK_STATS_TOKEN="fake")

    def run(*args, check=True):
        return subprocess.run([LAB, "method", *args], env=env, cwd=tmp_path, capture_output=True,
                              check=check, text=True)
    return run


def test_new_is_local_and_wont_overwrite(method, tmp_path):
    method("new", "trial", "--from", "mediation")
    draft = tmp_path / "method-drafts/trial"
    assert (draft / "manifest.yaml").read_text().startswith("id: trial\n")
    assert "mediator" in (draft / "method.R").read_text()
    (draft / "method.R").write_text("my draft")
    for args in [("new", "trial"), ("new", "../outside"), ("new", "x", "--from", "../other"),
                 ("approve", "trial"), ("dev", "trial", "--data")]:
        assert method(*args, check=False).returncode in (1, 2)
    assert (draft / "method.R").read_text() == "my draft"


@pytest.mark.parametrize("action", ["dev", "test"])
def test_container_receives_only_draft_files(method, tmp_path, action):
    stub = tmp_path / "podman"
    stub.write_text("""#!/bin/sh
case "$1" in
  image) exit 0 ;;
  run) printf '%s\\n' "$@" > args; cat > input.tar; exit 15 ;;
  *) exit 99 ;;
esac
""")
    stub.chmod(0o755)
    method("new", "trial")
    draft = tmp_path / "method-drafts/trial"
    (draft / "other.csv").write_text("unrelated")
    (draft / "tests/fixture.tsv").write_text("unrelated")
    assert method(action, "trial", check=False).returncode == 15
    args = (tmp_path / "args").read_text().splitlines()
    assert {"--network=none", "--read-only", "--cap-drop=all", "--user=65534:65534"} <= set(args)
    assert not any(a.startswith(("-v", "--volume", "--mount", "--env-file")) for a in args)
    assert [a for a in args if a.startswith("--env")] == ["--env=HOME=/tmp"]
    with tarfile.open(tmp_path / "input.tar") as stream:
        assert all(member.isfile() for member in stream)
        assert set(stream.getnames()) == {"method.R", "sdk.R", "manifest.yaml",
                                          "example.R" if action == "dev" else "tests/test.R"}


def test_links_and_missing_tests_are_rejected(method, tmp_path):
    method("new", "trial")
    tests = tmp_path / "method-drafts/trial/tests"
    (tests / "test.R").rename(tests / "test.txt")
    assert "at least one" in method("test", "trial", check=False).stderr
    (tests / "link.R").symlink_to(tmp_path / "site.env")
    assert "regular" in method("test", "trial", check=False).stderr


@pytest.fixture
def host_r():
    if not shutil.which("Rscript"):
        pytest.skip("Rscript unavailable")
    if subprocess.call(["Rscript", "--vanilla", "-e", 'quit(status = !requireNamespace("yaml", quietly=TRUE))']):
        pytest.skip("R package yaml unavailable")


@pytest.mark.parametrize("name", TEMPLATES)
def test_templates(method, tmp_path, host_r, name):
    if name == "firth_logistic" and subprocess.call(
            ["Rscript", "--vanilla", "-e", 'quit(status = !requireNamespace("brglm2", quietly=TRUE))']):
        pytest.skip("R package brglm2 is in the SDK image")
    method("new", name)
    for action in ("dev", "test"):
        subprocess.run(["Rscript", "--vanilla", SDK / "sdk.R", action, name],
                       cwd=tmp_path / "method-drafts" / name, check=True)


def test_contract(method, tmp_path, host_r):
    method("new", "trial")
    draft = tmp_path / "method-drafts/trial"
    (draft / "tests/contract.R").write_text('''
reject <- function(expr) stopifnot(inherits(try(expr, silent = TRUE), "try-error"))
d <- synthetic_inputs()
reject(run_method(d, list(alternative = "other")))
reject(run_method(d, list(alternative = "less", extra = TRUE)))
reject(run_method(d, list("less")))
environment(run_method) <- environment()
manifest$allowed_combinations <- list(list())
reject(run_method(d, list("unexpected")))
manifest$allowed_combinations <- list(list(alternative = "less", adjusted = FALSE),
                                      list(alternative = "greater", adjusted = TRUE))
reject(run_method(d, list(alternative = "less", adjusted = TRUE)))
stopifnot(is.finite(run_method(d, list(adjusted = TRUE, alternative = "greater"))$p))
reject(run_method(c(d, list(id = 1:200))))
d$x[1] <- NA
reject(run_method(d))
for (bad in list("text", NaN, Inf, c(1, 2), c(label = 1), structure(1, note = "extra")))
  reject(check_result(list(effect = bad), "effect"))
reject(check_result(list(effect = 1, p = 2), c("effect", "p")))
reject(check_result(list(effect = 1, rows = 2), "effect"))
reject(check_result(list(status = "free text"), "effect"))
''')
    cmd = ["Rscript", "--vanilla", SDK / "sdk.R", "test", "trial"]
    subprocess.run(cmd, cwd=draft, check=True)
    (draft / "method.R").write_text('fit_method <- function(x,y,options) list(effect=x)')
    assert subprocess.run(cmd, cwd=draft).returncode != 0
    assert subprocess.run(cmd[:-1] + ["other"], cwd=draft).returncode != 0


@pytest.mark.skipif(os.getenv("AIRLOCK_TEST_METHOD_PODMAN") != "1", reason="opt-in Podman integration")
@pytest.mark.parametrize("name", TEMPLATES)
def test_isolated_drafts(method, tmp_path, name):
    method("new", name)
    (tmp_path / "method-drafts" / name / "tests" / "isolation.R").write_text('''
stopifnot(!any(file.exists(c("/data", "/state", "/projects", "/run/podman/podman.sock"))),
          !nzchar(Sys.getenv("AIRLOCK_STATS_TOKEN")), !nzchar(Sys.getenv("LAB_ENV")),
          !any(grepl("eth", readLines("/proc/net/dev"))))
''')
    assert "$" in method("dev", name).stdout
    assert "PASS tests/isolation.R" in method("test", name).stdout
