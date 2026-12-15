from pathlib import Path

import pytest

import runner_output

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture(autouse=True)
def ids(monkeypatch):
    monkeypatch.setenv("SAMPLE_ID_FILE", str(DATA / "dummy_sample_ids.txt"))


def show(tmp_path, capsys, text, status="0", max_lines=None):
    log = tmp_path / "run.log"
    log.write_text(text)
    argv = ["runner_output.py", str(log), status, "/real/side/run.log"] + ([str(max_lines)] if max_lines else [])
    assert runner_output.main(argv) == 0
    return capsys.readouterr().out


def test_clean_output_is_shown(tmp_path, capsys):
    out = show(tmp_path, capsys, "loaded 40 samples\nwrote summary/qc.tsv\n")
    assert "status 0; full log: /real/side/run.log" in out
    assert "wrote summary/qc.tsv" in out


def test_long_output_shows_the_tail(tmp_path, capsys):
    # zero-padded so no line is the bare number 17, which is a (short) dummy sample ID
    out = show(tmp_path, capsys, "".join(f"line {i:05d}\n" for i in range(500)), max_lines=10)
    assert "(last 10 of 500 lines)" in out and "line 00499" in out and "line 00489" not in out


def test_a_bare_number_equal_to_a_short_id_withholds(tmp_path, capsys):
    """Strict by design: with short numeric IDs, any matching number withholds the whole log."""
    assert "Output withheld" in show(tmp_path, capsys, "processed 17 files\n")


@pytest.mark.parametrize("text, error", [
    ("Traceback (most recent call last):\n  ...\nKeyError: '17'\n", "KeyError"),      # short numeric ID
    ("Error in subset(x, id == \"GTX-0003\"): not found\n", "R error"),
    ("ValueError: sample GTX-0012_dlpfc has no genotype\n", "ValueError"),
])
def test_output_with_ids_is_withheld(tmp_path, capsys, text, error):
    out = show(tmp_path, capsys, text, status="1")
    assert "Output withheld" in out and f"Error types found: {error}" in out
    assert "GTX" not in out and "'17'" not in out


def test_missing_id_list_withholds(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SAMPLE_ID_FILE", str(tmp_path / "none.txt"))
    out = show(tmp_path, capsys, "anything\n")
    assert "Output withheld: Sample ID list not found" in out and "anything" not in out


def test_empty_output(tmp_path, capsys):
    assert "(no output)" in show(tmp_path, capsys, "")
