from pathlib import Path

import pytest

import server
from airlock_core.guard import IdGuard, PrivacyRules, UserError

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"
BASE = ROOT / "airlock_core" / "privacy_rules.toml"
RADC = ROOT / "config" / "profiles" / "radc-rosmap" / "privacy_rules.toml"
RULES = PrivacyRules([BASE, RADC])  # the base rules plus a cohort profile, as a site would run them


def refused(text: str, suffix: str) -> str:
    with pytest.raises(UserError) as e:
        RULES.check_text(text, suffix)
    return str(e.value)


# ---------------------------------------------------------------- age
def test_age_above_89_is_refused_without_leaking_the_value():
    msg = refused("age_death\tdx\n93\tAD\n85\tNCI\n", ".tsv")
    assert "age_death" in msg and '"90+"' in msg
    assert "93" not in msg


@pytest.mark.parametrize("value", ["90+", "89", "89.0", "NA", ""])
def test_grouped_or_low_ages_pass(value):
    RULES.check_text(f"age,dx\n{value},AD\n", ".csv")


def test_age_column_names_match_ignoring_case_and_separators():
    refused("Age_Death,dx\n95,AD\n", ".csv")
    refused("AGE-AT-VISIT,dx\n90.5,AD\n", ".csv")


def test_only_exact_column_names_are_rules():
    RULES.check_text("group\tmean_age\nAD\t91.2\n", ".tsv")


# ---------------------------------------------------------------- dates and forbidden columns
def test_full_dates_are_refused_but_years_pass():
    refused("visit_date,dx\n2015-03-02,AD\n", ".csv")
    RULES.check_text("visit_date,dx\n2015,AD\nNA,NCI\n", ".csv")


def test_forbidden_column_is_refused_even_when_empty():
    assert "zip_code" in refused("zip_code,n\n,10\n", ".csv")


# ---------------------------------------------------------------- other file types
def test_txt_detects_tabs_commas_and_whitespace():
    refused("age\tdx\n91\tAD\n", ".txt")
    refused("age,dx\n91,AD\n", ".txt")
    refused("age dx\n91 AD\n", ".txt")


def test_markdown_tables():
    md = "# Result\n\nSome text.\n\n| age | dx |\n|---:|:---|\n| 92 | AD |\n"
    refused(md, ".md")
    RULES.check_text(md.replace("92", "90+"), ".md")


@pytest.mark.parametrize("doc", [
    '[{"age": 91, "dx": "AD"}]',
    '{"cohort": {"subjects": [{"age_death": 97}]}}',
    '{"columns": ["age", "dx"], "data": [[95, "AD"]]}',
    '{"age": [70, 91]}',
])
def test_json_shapes(doc):
    refused(doc, ".json")


def test_json_booleans_and_grouped_ages_pass():
    RULES.check_text('[{"age": "90+", "alive": true}]', ".json")


def test_unparseable_json_is_refused():
    refused("{not json", ".json")


def test_missing_rules_file_refuses(tmp_path):
    with pytest.raises(UserError):
        PrivacyRules(tmp_path / "missing.toml").check_text("age\n50\n", ".tsv")


def test_rule_edits_apply_without_restart(tmp_path):
    f = tmp_path / "rules.toml"
    f.write_text('[age]\nmax = 89\ncolumns = ["age"]\n')
    rules = PrivacyRules(f)
    rules.check_text("age\n85\n", ".tsv")
    f.write_text('[age]\nmax = 80\ncolumns = ["age"]\n')
    with pytest.raises(UserError):
        rules.check_text("age\n85\n", ".tsv")


# ---------------------------------------------------------------- base rules and profiles
def test_base_rules_alone_know_generic_names_only():
    base = PrivacyRules(BASE)
    base.check_text(person_rows("msex,educ,tangles", 20), ".csv")           # cohort names: profile only
    with pytest.raises(UserError):
        base.check_text(person_rows("sex,education,tangles", 20), ".csv")
    assert "msex, educ" in refused(person_rows("msex,educ,tangles", 20), ".csv")


def test_profile_lists_add_and_values_replace(tmp_path):
    prof = tmp_path / "profile.toml"
    prof.write_text('[age]\nmax = 80\ncolumns = ["age_v1"]\n')
    rules = PrivacyRules([BASE, prof])
    with pytest.raises(UserError):
        rules.check_text("age_v1\n85\n", ".tsv")      # added column, replaced maximum
    with pytest.raises(UserError):
        rules.check_text("age\n85\n", ".tsv")         # base columns kept
    PrivacyRules(BASE).check_text("age\n85\n", ".tsv")


def test_missing_profile_file_refuses(tmp_path):
    with pytest.raises(UserError):
        PrivacyRules([BASE, tmp_path / "missing.toml"]).check_text("n\n50\n", ".tsv")


def test_settings_read_the_profile_list(monkeypatch, tmp_path):
    from airlock_core import settings
    monkeypatch.delenv("PRIVACY_RULES_FILE", raising=False)
    monkeypatch.setenv("PRIVACY_PROFILE", f"{RADC}, {tmp_path / 'b.toml'}")
    assert settings.privacy_rules_files() == [BASE, RADC, tmp_path / "b.toml"]
    for none in ["none", " NONE "]:
        monkeypatch.setenv("PRIVACY_PROFILE", none)
        assert settings.privacy_rules_files() == [BASE]


@pytest.mark.parametrize("value", [None, "", " ", ",", "none,/app/profiles/x.toml"])
def test_privacy_profile_is_required(monkeypatch, value):
    from airlock_core import settings
    if value is None:
        monkeypatch.delenv("PRIVACY_PROFILE", raising=False)
    else:
        monkeypatch.setenv("PRIVACY_PROFILE", value)
    with pytest.raises(settings.MissingSetting, match="PRIVACY_PROFILE"):
        settings.privacy_rules_files()


# ---------------------------------------------------------------- read_summary end to end
@pytest.fixture
def summary_server(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.setattr(server, "RULES", RULES)
    return server


def test_read_summary_returns_rounded_file(summary_server):
    out = summary_server.read_summary("p1", "rounded.csv")
    assert "90+" in out and not out.startswith("Error")


def test_read_summary_refuses_unrounded_ages(summary_server):
    out = summary_server.read_summary("p1", "unrounded.csv")
    assert out.startswith("Error:") and "age_death" in out and "93" not in out


def test_read_summary_allows_aggregates_named_differently(summary_server):
    assert "91.2" in summary_server.read_summary("p1", "group_means.tsv")


# ---------------------------------------------------------------- gzipped summaries
def test_read_summary_reads_gzipped_files(summary_server):
    out = summary_server.read_summary("p1", "rounded.csv.gz")
    assert out == (DATA / "projects/p1/summary/rounded.csv").read_text()


def test_gzipped_files_get_the_same_checks(summary_server):
    out = summary_server.read_summary("p1", "unrounded.csv.gz")
    assert out.startswith("Error:") and "age_death" in out and "93" not in out
    out = summary_server.read_summary("p1", "with_id.tsv.gz")
    assert "look like sample IDs" in out and "GTX" not in out


def test_gzip_errors_and_types(summary_server):
    assert "not valid gzip" in summary_server.read_summary("p1", "broken.csv.gz")
    assert summary_server.read_summary("p1", "model.rds.gz").startswith("Error: Supported formats")


def test_decompressed_size_is_capped(summary_server, monkeypatch):
    monkeypatch.setattr(server, "MAX_SUMMARY_MB", 10 / 1024 ** 2)  # 10 bytes
    out = summary_server.read_summary("p1", "rounded.csv.gz")
    assert "too large" in out and "uncompressed" in out


# ---------------------------------------------------------------- tables with one row per person
def person_rows(header: str, n: int, sep: str = ",") -> str:
    k = len(header.split(sep))
    return header + "\n" + "".join(sep.join(str(70 + (i + j) % 19) for j in range(k)) + "\n" for i in range(n))


def test_per_person_table_is_refused_naming_columns_not_values():
    msg = refused(person_rows("age_death,msex,apoe4,tangles", 12), ".csv")
    assert "one row per person" in msg and "12 rows" in msg and "age_death, msex, apoe4" in msg
    assert "processed/" in msg and "70" not in msg


@pytest.mark.parametrize("header", [
    "AgeAtDeath,Sex,tangles",          # camelCase
    "age_bl,educ_years,amyloid",       # 4+ letter word inside a part
    "Gender,Race,BMI",
])
def test_person_column_names(header):
    assert "one row per person" in refused(person_rows(header, 10), ".csv")


def test_rule_columns_count_as_personal():
    rows = "".join(f"{2000 + i},{i % 2},{i}\n" for i in range(10))
    assert "visit_date, msex" in refused("visit_date,msex,mmse\n" + rows, ".csv")  # [year_only] column


@pytest.mark.parametrize("header", [
    "age_group,sex,n",                 # counts by group
    "dx,msex,mean_tangles",
    "gene,age_beta,sex_beta,p.value",  # model results
    "age,sex,logFC",
    "AgeGroup,Sex,nCases",             # camelCase statistic
])
def test_aggregates_with_statistic_columns_pass(header):
    RULES.check_text(person_rows(header, 40), ".csv")


def test_few_rows_or_one_person_column_pass():
    RULES.check_text(person_rows("age_death,msex,tangles", 9), ".csv")
    RULES.check_text(person_rows("msex,tangles,amyloid", 50), ".csv")
    RULES.check_text(person_rows("phenotype,tangles,amyloid,gpath", 50), ".csv")  # correlations between phenotypes


def test_short_words_match_only_whole_parts():
    RULES.check_text(person_rows("sexton,dxa,ageing", 20), ".csv")


def test_per_person_tables_in_other_formats():
    refused(person_rows("age\tsex\ttangles", 10, "\t"), ".tsv")
    refused(person_rows("age sex tangles", 10, " "), ".txt")
    md = "# Data\n\n| age | sex |\n|---|---|\n" + "| 70 | 1 |\n" * 10
    refused(md, ".md")
    RULES.check_text(md.replace("| sex |", "| sex | n |"), ".md")


@pytest.mark.parametrize("doc", [
    "[" + ",".join('{"age": 70, "sex": 1}' for _ in range(10)) + "]",
    '{"columns": ["age", "sex"], "data": [' + ",".join("[70, 1]" for _ in range(10)) + "]}",
    '{"age": [' + ",".join(["70"] * 10) + '], "sex": [' + ",".join(["1"] * 10) + "]}",
    '{"age": {' + ",".join(f'"{i}": 70' for i in range(10)) + '}, "sex": {' + ",".join(f'"{i}": 1' for i in range(10)) + "}}",
    "{" + ",".join(f'"{i}": {{"age": 70, "sex": 1}}' for i in range(10)) + "}",
    '{"result": {"subjects": [' + ",".join('{"age": 70, "sex": 1}' for _ in range(10)) + "]}}",
])
def test_per_person_json_shapes(doc):
    refused(doc, ".json")


def test_json_aggregates_pass():
    RULES.check_text("[" + ",".join('{"age_group": "70-79", "sex": 1, "n": 12}' for _ in range(10)) + "]", ".json")
    RULES.check_text('{"AD": {"n": 40, "mean_age": 85}, "NCI": {"n": 55, "mean_age": 84}}', ".json")


def test_rule_is_off_without_the_section(tmp_path):
    f = tmp_path / "rules.toml"
    f.write_text('[age]\nmax = 89\ncolumns = ["age"]\n')
    PrivacyRules(f).check_text(person_rows("age,sex,tangles", 50), ".csv")


def test_read_summary_refuses_a_gzipped_per_person_table(summary_server):
    out = summary_server.read_summary("p1", "per_person.csv.gz")
    assert out.startswith("Error:") and "one row per person" in out
