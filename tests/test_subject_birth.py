"""Unit tests for the ``mcmed_subject_birth`` pre-stage (one estimated birth time per patient)."""

from datetime import datetime, timedelta
from importlib.metadata import entry_points

import polars as pl
import pytest

from MC_MED_MEDS.mcmed_subject_birth import STAGE_NAME, estimate_births, write_births

YEAR = timedelta(days=365.2425)


def births_by_mrn(rows: list[tuple[str, str, str]]) -> dict[str, dict[str, str]]:
    """Run the estimator on ``(MRN, Age, Arrival_time)`` rows and index the result by MRN."""
    visits = pl.DataFrame(rows, schema=["MRN", "Age", "Arrival_time"], orient="row")
    return {row["MRN"]: row for row in estimate_births(visits).iter_rows(named=True)}


def birth(row: dict[str, str]) -> datetime:
    return datetime.strptime(row["birth_time"], "%Y-%m-%dT%H:%M:%S")


def test_stage_is_registered():
    eps = {ep.name: ep.value for ep in entry_points(group="MEDS_transforms.stages")}
    assert eps.get(STAGE_NAME) == "MC_MED_MEDS.mcmed_subject_birth:main"


def test_single_visit_is_mid_year_before_arrival():
    out = births_by_mrn([("1", "40", "2200-01-01T00:00:00Z")])
    assert birth(out["1"]) == datetime(2200, 1, 1) - 40.5 * YEAR
    assert out["1"]["n_visits"] == "1" and out["1"]["ages_clipped"] == "false"


def test_visits_are_averaged():
    # Two visits a year apart whose perturbed ages disagree (41 then 40): the per-visit estimates are
    # 41.5 and 40.5 years before their arrivals, i.e. 2158-07-02 and 2160-07-02 (approximately).
    out = births_by_mrn([("1", "41", "2200-01-01T00:00:00Z"), ("1", "40", "2201-01-01T00:00:00Z")])
    first = datetime(2200, 1, 1) - 41.5 * YEAR
    second = datetime(2201, 1, 1) - 40.5 * YEAR
    assert abs(birth(out["1"]) - (first + (second - first) / 2)) <= timedelta(seconds=1)
    assert out["1"]["n_visits"] == "2"


def test_clipped_ages_are_left_out_when_another_age_exists():
    out = births_by_mrn(
        [
            ("1", "18", "2200-01-01T00:00:00Z"),
            ("1", "20", "2200-01-01T00:00:00Z"),
            ("2", "90", "2200-01-01T00:00:00Z"),
            ("2", "88", "2200-01-01T00:00:00Z"),
        ]
    )
    assert birth(out["1"]) == datetime(2200, 1, 1) - 20.5 * YEAR
    assert birth(out["2"]) == datetime(2200, 1, 1) - 88.5 * YEAR
    assert {r["n_visits"] for r in out.values()} == {"1"}
    assert {r["ages_clipped"] for r in out.values()} == {"false"}


def test_only_clipped_ages_still_give_a_birth():
    out = births_by_mrn([("1", "90", "2200-01-01T00:00:00Z"), ("1", "90", "2201-01-01T00:00:00Z")])
    assert out["1"]["n_visits"] == "2" and out["1"]["ages_clipped"] == "true"


def test_every_arrival_layout_parses_and_unusable_visits_are_skipped():
    out = births_by_mrn(
        [
            ("1", "40", "2200-01-01 00:00:00"),  # space-separated
            ("1", "", "2200-01-01T00:00:00Z"),  # no age
            ("1", "40", "not a time"),  # unparsable arrival
            ("2", "", "2200-01-01T00:00:00Z"),  # nothing usable: no row
        ]
    )
    assert set(out) == {"1"}
    assert birth(out["1"]) == datetime(2200, 1, 1) - 40.5 * YEAR
    assert out["1"]["n_visits"] == "1"


def test_write_births_is_all_string_and_atomic(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    pl.DataFrame(
        {
            "MRN": ["2", "1"],
            "CSN": ["20", "10"],
            "Age": ["30", "40"],
            "Arrival_time": ["2300-01-01T00:00:00Z"] * 2,
        }
    ).write_csv(raw / "visits.csv")

    assert write_births(raw, tmp_path / "out") == 2
    df = pl.read_parquet(tmp_path / "out" / "subject_birth.parquet")
    assert df.columns == ["MRN", "birth_time", "n_visits", "ages_clipped"]
    assert all(dtype == pl.String for dtype in df.schema.values())
    assert df["MRN"].to_list() == ["1", "2"]
    assert not list((tmp_path / "out").glob(".*.tmp")), "temporary file left behind"


def test_missing_visits_csv_is_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="No visits.csv"):
        write_births(tmp_path, tmp_path / "out")
