"""IdGuard finds IDs with set lookups; check it gives the same answers as the one-big-regex method it replaced."""

import random
import re
from pathlib import Path

from airlock_core.guard import IdGuard, _TOKEN_SPLIT, norm

DATA = Path(__file__).resolve().parent / "data"


class RegexGuard:
    """The old method: one regex of all long IDs (normalized for finding, as written for masking)."""

    def __init__(self, guard: IdGuard, raw: list[str]):
        self.ids = guard._ids
        long = sorted({i for i in self.ids if len(i) >= guard.min_len}, key=len, reverse=True)
        self.re = re.compile("|".join(map(re.escape, long))) if long else None
        long_raw = sorted({r for r in raw if len(norm(r)) >= guard.min_len}, key=len, reverse=True)
        self.raw_re = re.compile("|".join(map(re.escape, long_raw)), re.I)

    def mask(self, s):
        if not self.contains_id(s):
            return s
        out = self.raw_re.sub("<ID>", s)
        return "<ID>" + "".join(Path(s).suffixes) if self.contains_id(out.replace("<ID>", "")) else out

    def contains_id(self, s):
        n = norm(s)
        return n in self.ids or bool(self.re and self.re.search(n))

    def text_has_id(self, text, strict=True):
        for tok in _TOKEN_SPLIT.split(text):
            if not tok or tok == "<ID>":
                continue
            n = norm(tok)
            if (strict and n in self.ids) or (self.re and self.re.search(n)):
                return True
        return False


def ids_file(tmp_path, extra=()):
    f = tmp_path / "ids.txt"
    f.write_text((DATA / "dummy_sample_ids.txt").read_text() + "".join(f"{x}\n" for x in extra))
    return f


def random_strings(seed, n=3000):
    """Strings with dummy IDs in many spellings and positions, near misses, short IDs and noise."""
    rng = random.Random(seed)
    ids = [f"GTX-{i:04d}" for i in range(1, 41)] + ["SM-7QX2", "ab12cd", "GTX-0001-B"]
    pieces = ids + ["GTX-0041", "GTX-00", "TX-0001", "17", "170", "1.7", "gene", "APOE", "p=0.001", "<ID>",
                    "_", "-", ".", " ", "\t", "/", ",", "rna.bam", "x"]

    def spell(s):
        s = s.lower() if rng.random() < 0.3 else s
        return s.replace("-", rng.choice(["-", "_", "", "."]))
    for _ in range(n):
        yield "".join(spell(rng.choice(pieces)) for _ in range(rng.randint(1, 8)))


def test_same_answers_as_the_regex_method(tmp_path):
    f = ids_file(tmp_path, ["SM-7QX2", "ab12cd", "GTX-0001-B"])
    guard = IdGuard(f)
    guard.ensure()
    old = RegexGuard(guard, [l.strip() for l in f.read_text().splitlines() if l.strip()])
    found = 0
    for s in random_strings(1):
        assert guard.contains_id(s) == old.contains_id(s), s
        assert guard.mask(s) == old.mask(s), s
        for strict in (True, False):
            assert guard.text_has_id(s, strict) == old.text_has_id(s, strict), (s, strict)
        found += guard.contains_id(s)
    assert 500 < found < 2900          # the strings cover both outcomes


def test_short_ids_only_match_whole_values(tmp_path):
    guard = IdGuard(ids_file(tmp_path))
    guard.ensure()
    assert guard.contains_id("17") and guard.text_has_id("n\t17", strict=True)
    assert not guard.contains_id("170") and not guard.text_has_id("n\t17", strict=False)
    assert guard.contains_id("run_gtx0003.bam") and guard.text_has_id("a,b GTX_0003x", strict=False)


def test_speed_with_many_ids(tmp_path):
    import time
    rng = random.Random(2)
    many = [f"ZZ{rng.randint(10**7, 10**8 - 1)}" for _ in range(40000)] + [f"Q{rng.randint(10**6, 10**7 - 1)}"
                                                                            for _ in range(10000)]
    guard = IdGuard(ids_file(tmp_path, many))
    guard.ensure()
    text = "\n".join(f"gene{i}\t{rng.random():.4f}\t{rng.random():.2e}" for i in range(20000))   # ~0.5 MB
    t = time.perf_counter()
    assert not guard.text_has_id(text)
    assert guard.text_has_id(text + "\nx\tGTX-0005")
    names = [f"{i}_R1.fastq.gz" for i in many[:2000]]
    assert {guard.mask(n) for n in names} == {"<ID>_R1.fastq.gz"}
    assert time.perf_counter() - t < 5


def test_numeric_ids_also_match_without_leading_zeros(tmp_path):
    guard = IdGuard(ids_file(tmp_path, ["00012345", "12345678", "00000000"]))
    guard.ensure()
    assert guard.contains_id("12345") and guard.is_id("00012345")
    assert guard.text_has_id("projid,age\n12345,85\n", strict=True)       # a cell of a numeric column
    assert not guard.text_has_id("projid,age\n12345,85\n", strict=False)  # whole values only, like short IDs
    assert not guard.text_has_id("p\t0.1123455\nx\t112345\n", strict=True)  # not inside other numbers
    assert guard.mask("12345") == "<ID>"
    assert not guard.contains_id("2345678")                                   # no zeros to drop: no extra form
    assert not guard.contains_id("0") and not guard.contains_id("")           # an all-zero ID adds nothing
