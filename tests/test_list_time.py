"""Unit tests for the ``mcmed_list_time`` pre-stage (when the PMH and home-medication lists are placed)."""

from importlib.metadata import entry_points

import polars as pl
import pytest

from MC_MED_MEDS.mcmed_list_time import (
    CSN_TABLE_TIMES,
    STAGE_NAME,
    VISIT_TIMES,
    compute_list_times,
    write_list_times,
)


def visits_frame(rows: list[dict[str, str | None]]) -> pl.DataFrame:
    """visits.csv rows with every column the stage reads; unset columns are null."""
    cols = ["MRN", "CSN", "Hosp_LOS", *VISIT_TIMES]
    return pl.DataFrame([{c: r.get(c) for c in cols} for r in rows], schema=dict.fromkeys(cols, pl.String))


def list_times(visits: pl.DataFrame, **tables: pl.DataFrame) -> dict[str, str]:
    out = compute_list_times(visits, tables)
    return dict(zip(out["MRN"].to_list(), out["list_time"].to_list()))


def test_stage_is_registered():
    eps = {ep.name: ep.value for ep in entry_points(group="MEDS_transforms.stages")}
    assert eps.get(STAGE_NAME) == "MC_MED_MEDS.mcmed_list_time:main"


def test_list_time_is_the_midnight_after_the_last_visit():
    visits = visits_frame(
        [
            {
                "MRN": "1",
                "CSN": "10",
                "Arrival_time": "2200-01-01T10:00:00Z",
                "Departure_time": "2200-01-01T14:00:00Z",
            },
            {
                "MRN": "1",
                "CSN": "11",
                "Arrival_time": "2200-02-01T23:00:00Z",
                "Departure_time": "2200-02-02T01:00:00Z",
            },
        ]
    )
    assert list_times(visits) == {"1": "2200-02-03T00:00:00"}


def test_reconstructed_discharge_counts_and_negative_los_does_not():
    visits = visits_frame(
        [
            {
                "MRN": "1",
                "CSN": "10",
                "Arrival_time": "2200-01-01T10:00:00Z",
                "Hosp_LOS": "5",
                "Departure_time": "2200-01-01T14:00:00Z",
            },
            {
                "MRN": "2",
                "CSN": "20",
                "Arrival_time": "2200-01-01T10:00:00Z",
                "Hosp_LOS": "-3",
                "Dispo_time": "2200-01-01 12:00:00",
            },
        ]
    )
    assert list_times(visits) == {"1": "2200-01-07T00:00:00", "2": "2200-01-02T00:00:00"}


def test_later_events_of_csn_tables_move_the_list_time():
    visits = visits_frame(
        [
            {
                "MRN": "1",
                "CSN": "10",
                "Arrival_time": "2200-01-01T10:00:00Z",
                "Departure_time": "2200-01-01T14:00:00Z",
            }
        ]
    )
    orders = pl.DataFrame(
        {
            "CSN": ["10", "99"],
            "Order_time": ["2200-01-01T11:00:00Z", "2300-01-01T00:00:00Z"],
            "First_admin_time": ["2200-01-03T08:00:00Z", None],
        }
    )
    # CSN 99 belongs to no visit and is ignored.
    assert list_times(visits, orders=orders) == {"1": "2200-01-04T00:00:00"}
    assert set(CSN_TABLE_TIMES) == {"orders", "labs", "rads", "numerics"}


def test_patient_without_a_parseable_time_gets_no_row():
    visits = visits_frame([{"MRN": "1", "CSN": "10", "Arrival_time": "not a time"}])
    assert list_times(visits) == {}


def test_write_list_times_reads_every_table_and_is_atomic(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    visits_frame(
        [
            {"MRN": "2", "CSN": "20", "Arrival_time": "2300-01-01T00:00:00Z"},
            {"MRN": "1", "CSN": "10", "Arrival_time": "2300-01-01T00:00:00Z"},
        ]
    ).write_csv(raw / "visits.csv")
    for name, cols in CSN_TABLE_TIMES.items():
        pl.DataFrame({"CSN": ["10"], **{c: ["2300-01-05T00:00:00Z"] for c in cols}}).write_csv(
            raw / f"{name}.csv"
        )
    pl.DataFrame({"CSN": ["20"], "Time": ["2300-01-09T00:00:00Z"]}).write_csv(raw / "numerics.csv")

    assert write_list_times(raw, tmp_path / "out") == 2
    df = pl.read_csv(tmp_path / "out" / "subject_list_time.csv", infer_schema=False)
    assert df.columns == ["MRN", "list_time"]
    assert df.rows() == [("1", "2300-01-06T00:00:00"), ("2", "2300-01-10T00:00:00")]
    assert not list((tmp_path / "out").glob(".*.tmp")), "temporary file left behind"


def test_missing_table_is_a_clear_error(tmp_path):
    visits_frame([{"MRN": "1", "CSN": "10", "Arrival_time": "2300-01-01T00:00:00Z"}]).write_csv(
        tmp_path / "visits.csv"
    )
    with pytest.raises(FileNotFoundError, match="No orders.csv"):
        write_list_times(tmp_path, tmp_path / "out")
