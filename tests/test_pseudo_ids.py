import random
import re
from pathlib import Path

import pytest

from airlock_core import pseudo_ids
from airlock_core.guard import IdGuard, UserError
from airlock_core.pseudo_ids import PseudoIdMap, assign, read_id_list

DATA = Path(__file__).resolve().parent / "data"
PROJECT_IDS = read_id_list(DATA / "dummy_project_ids.txt")


@pytest.fixture
def guard():
    return IdGuard(DATA / "dummy_sample_ids.txt")


@pytest.fixture
def mapping(tmp_path, guard):
    path = tmp_path / "pseudo_ids" / "p1.tsv"
    m, added = assign(path, PROJECT_IDS, guard)
    m.save(path)
    assert added == len(PROJECT_IDS)
    return path


def test_every_sample_gets_a_unique_well_formed_pseudo_id(mapping):
    m = PseudoIdMap.load(mapping)
    pseudo = m.to_pseudo(PROJECT_IDS)
    assert len(set(pseudo)) == len(PROJECT_IDS)
    assert all(re.fullmatch(r"P\d{4}", p) for p in pseudo)


def test_numbers_do_not_follow_the_real_id_order(mapping):
    pseudo = PseudoIdMap.load(mapping).to_pseudo(sorted(PROJECT_IDS))
    assert pseudo != sorted(pseudo)  # chance of a sorted result by luck: 1/40!
    assert [int(p[1:]) for p in sorted(pseudo)] != list(range(1, len(pseudo) + 1))  # not 1..N


def test_mapping_is_fixed_and_new_samples_are_appended(tmp_path, guard):
    path = tmp_path / "p1.tsv"
    m1, _ = assign(path, PROJECT_IDS[:30], guard)
    m1.save(path)
    m2, added = assign(path, PROJECT_IDS, guard)  # rerun with 10 more samples
    assert added == 10
    assert m2.to_pseudo(PROJECT_IDS[:30]) == m1.to_pseudo(PROJECT_IDS[:30])
    assert len(set(m2.to_pseudo(PROJECT_IDS))) == 40
    m2.save(path)
    _, again = assign(path, PROJECT_IDS, guard)
    assert again == 0


def test_lookup_ignores_id_formatting_and_pseudo_case(mapping):
    m = PseudoIdMap.load(mapping)
    p = m.to_pseudo(["GTX-0007"])[0]
    assert m.to_pseudo(["gtx_0007"]) == [p]
    assert m.to_real([p.lower(), f" {p} "]) == ["GTX-0007", "GTX-0007"]


def test_round_trip(mapping):
    m = PseudoIdMap.load(mapping)
    assert m.to_real(m.to_pseudo(PROJECT_IDS)) == PROJECT_IDS


def test_pseudo_ids_never_look_like_real_ids(tmp_path):
    # A sample ID list full of 4-digit numbers: pseudo-IDs containing them must be skipped.
    ids = tmp_path / "ids.txt"
    numbers = [f"{n:04d}" for n in range(1, 9000)]
    ids.write_text("\n".join(numbers + PROJECT_IDS) + "\n")
    g = IdGuard(ids)
    m, _ = assign(tmp_path / "m.tsv", PROJECT_IDS, g, rng=random.Random(0))
    assert all(not g.text_has_id(p, strict=True) for p in m.to_pseudo(PROJECT_IDS))


def test_ids_missing_from_the_sample_id_list_are_refused(tmp_path, guard):
    with pytest.raises(UserError) as e:
        assign(tmp_path / "m.tsv", ["GTX-9999"], guard)
    assert "GTX-9999" not in str(e.value)


def test_errors_never_contain_real_ids(mapping):
    m = PseudoIdMap.load(mapping)
    with pytest.raises(UserError) as e:
        m.to_pseudo(["GTX-0001", "GTX-7777"])
    assert "GTX" not in str(e.value)
    with pytest.raises(UserError) as e:
        m.to_real(["P99999", "GTX-0003"])  # a real ID written by mistake
    assert "P99999" in str(e.value) and "GTX" not in str(e.value)


def test_mapping_file_is_private(mapping):
    assert mapping.stat().st_mode & 0o077 == 0


def test_read_id_list_skips_blanks_and_comments(tmp_path):
    f = tmp_path / "exclude.txt"
    f.write_text("# low mapping rate\nP0017\n\n  P0083  \n")
    assert read_id_list(f) == ["P0017", "P0083"]


# ---------------------------------------------------------------- CLI
def test_cli_assign_and_to_real_print_no_real_ids(tmp_path, capsys):
    mpath = tmp_path / "p1.tsv"
    sample_ids = str(DATA / "dummy_sample_ids.txt")
    argv = ["assign", str(mpath), str(DATA / "dummy_project_ids.txt"), "--sample-id-file", sample_ids]
    assert pseudo_ids.main(argv) == 0
    m = PseudoIdMap.load(mpath)
    exclude = tmp_path / "exclude.txt"
    exclude.write_text("\n".join(m.to_pseudo(["GTX-0017", "GTX-0003"])) + "\n")
    out_file = tmp_path / "exclude_real.txt"
    assert pseudo_ids.main(["to-real", str(mpath), str(exclude), str(out_file)]) == 0
    assert read_id_list(out_file) == ["GTX-0017", "GTX-0003"]
    out = capsys.readouterr()
    assert "GTX" not in out.out + out.err
    assert "40 samples" in out.out and "Wrote 2 real IDs" in out.out


def test_cli_hides_unexpected_error_details(tmp_path, capsys):
    bad = tmp_path / "m.tsv"
    bad.write_text("real_id\tpseudo_id\nGTX-0001\tP0001\nGTX-0001\tP0002\n")
    exclude = tmp_path / "x.txt"
    exclude.write_text("P0001\n")
    assert pseudo_ids.main(["to-real", str(bad), str(exclude), str(tmp_path / "o.txt")]) == 1
    assert "GTX" not in capsys.readouterr().err


# ---------------------------------------------------------------- width and growth
def test_width_can_be_reserved_up_front(tmp_path, guard):
    m, _ = assign(tmp_path / "m.tsv", PROJECT_IDS, guard, width=6)
    assert all(re.fullmatch(r"P\d{6}", p) for p in m.to_pseudo(PROJECT_IDS))


@pytest.mark.parametrize("width", [3, 7])
def test_width_outside_the_allowed_range_is_refused(tmp_path, guard, width):
    with pytest.raises(UserError):
        assign(tmp_path / "m.tsv", PROJECT_IDS, guard, width=width)


def test_width_of_an_existing_mapping_cannot_change(tmp_path, guard):
    path = tmp_path / "m.tsv"
    m, _ = assign(path, PROJECT_IDS[:10], guard, width=5)
    m.save(path)
    with pytest.raises(UserError):
        assign(path, PROJECT_IDS, guard, width=4)
    m2, added = assign(path, PROJECT_IDS, guard, width=5)  # same width is fine
    assert added == 30 and all(re.fullmatch(r"P\d{5}", p) for p in m2.to_pseudo(PROJECT_IDS))


def test_running_out_of_room_is_an_explicit_error(tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text("\n".join([f"{n:04d}" for n in range(1, 9991)] + PROJECT_IDS) + "\n")
    with pytest.raises(UserError) as e:
        assign(tmp_path / "m.tsv", PROJECT_IDS, IdGuard(ids))  # only 9 usable numbers left
    assert "--width" in str(e.value)


def test_cli_explains_a_missing_sample_id_list(tmp_path, capsys):
    argv = ["assign", str(tmp_path / "m.tsv"), str(DATA / "dummy_project_ids.txt"),
            "--sample-id-file", str(tmp_path / "nope.txt")]
    assert pseudo_ids.main(argv) == 1
    assert "--sample-id-file" in capsys.readouterr().err
