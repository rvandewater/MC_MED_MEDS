"""The ``mcmed_list_time`` pre-stage: when a patient's history and home-medication lists are placed.

``pmh.csv`` and ``meds.csv`` are keyed by patient (``MRN``), not by visit: PhysioNet documents them as
"organized by patient (MRN)", linked to the visits by ``MRN`` only, and describes ``Active`` as whether the
patient "was thought to be using the medication at the time of the visit", one visit per patient. Neither
the PhysioNet page nor the paper (Kansal et al., Sci Data 12, 1094 (2025)) gives an extraction time or a
visit for the lists. Each entry carries a date (``Noted_date``; ``Entry_date``, ``Start_date``, ``End_date``),
but the list is one snapshot per patient, taken at their last visit: in v1.0.1 almost no home-medication
entry (under 0.01%) is dated on or after the patient's last ED arrival day, and entries dated during an
earlier visit exist only for patients who came back. Placing each entry at its own date (MC-MED-MEDS up to
0.5.0) therefore let the inputs at a visit reveal whether the patient returns (rvandewater/MC_MED_MEDS#28).

So the whole list is placed at the time it is known to exist: after the patient's last visit. This stage
writes, per patient, ``list_time``: 00:00 of the day after the latest time the ETL places any visit-scoped
event of the patient, i.e. the latest of ``visits.csv``'s ``Arrival_time``, ``Roomed_time``,
``Dispo_time``, ``Admit_time``, ``Departure_time`` and reconstructed discharge (``Arrival_time`` plus
``Hosp_LOS`` days), ``orders.csv``'s ``Order_time`` and ``First_admin_time``, ``labs.csv``'s and
``rads.csv``'s ``Result_time`` and ``numerics.csv``'s ``Time``. Every list event then comes after every
other event of the patient (but ``MEDS_BIRTH``), so it is in no input window that ends at or before one of
them. Stamping the list at the last visit's arrival instead would make its presence a marker of "this is the
last visit".

MESSY cannot reduce over several tables, so this MEDS-Transforms stage, declared under ``etl.pre_stages`` in
the MESSY file, writes ``<output_dir>/subject_list_time.csv`` (``MRN``, ``list_time``), which the MESSY
file's ``pmh`` and ``meds`` tables join on ``MRN``. It is a csv so that ``convert_to_parquet`` infers its
``MRN`` type exactly as it does for ``pmh.csv`` and ``meds.csv``; a join needs both keys of one type. The raw
tree is never modified.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .mcmed_subject_birth import ARRIVAL_FORMATS

logger = logging.getLogger(__name__)

STAGE_NAME = "mcmed_list_time"
OUTPUT_PREFIX = "subject_list_time"
LIST_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

# The visit-scoped tables other than visits.csv, keyed by CSN, with the time columns the MESSY file places
# events at. Their latest time per visit is joined to visits.csv for the MRN.
CSN_TABLE_TIMES: dict[str, tuple[str, ...]] = {
    "orders": ("Order_time", "First_admin_time"),
    "labs": ("Result_time",),
    "rads": ("Result_time",),
    "numerics": ("Time",),
}
VISIT_TIMES = ("Arrival_time", "Roomed_time", "Dispo_time", "Admit_time", "Departure_time")


def _parse(col: str) -> Any:
    """A timestamp column parsed against every layout the MESSY file accepts (null where none matches)."""
    import polars as pl

    return pl.coalesce(
        [pl.col(col).str.strptime(pl.Datetime("us"), fmt, strict=False) for fmt in ARRIVAL_FORMATS]
    )


def compute_list_times(visits: Any, csn_tables: dict[str, Any] | None = None) -> Any:
    """The time each patient's PMH and home-medication lists are placed at.

    Args:
        visits: A polars ``LazyFrame`` or ``DataFrame`` with the string columns ``MRN``, ``CSN``,
            ``Hosp_LOS`` and the ``VISIT_TIMES``, as read from ``visits.csv``.
        csn_tables: Per table name of ``CSN_TABLE_TIMES``, a frame with string columns ``CSN`` and that
            table's time columns. Tables left out are not considered.

    Returns:
        A ``DataFrame`` sorted by ``MRN``, with string columns ``MRN`` and ``list_time``
        (``%Y-%m-%dT%H:%M:%S``): 00:00 of the day after the patient's latest visit-scoped time. Patients with
        no parseable time get no row.

    Examples:
        >>> import polars as pl
        >>> visits = pl.DataFrame({
        ...     "MRN": ["1", "1", "2"],
        ...     "CSN": ["10", "11", "20"],
        ...     "Arrival_time": ["2200-01-01T10:00:00Z", "2200-01-05T18:00:00Z", "2250-06-01 20:00:00"],
        ...     "Roomed_time": [None, None, None],
        ...     "Dispo_time": [None, None, None],
        ...     "Admit_time": [None, None, None],
        ...     "Departure_time": ["2200-01-01T14:00:00Z", "2200-01-06T00:00:00Z", "2250-06-02T03:00:00Z"],
        ...     "Hosp_LOS": ["", "3", "0"],
        ... })
        >>> rads = pl.DataFrame({"CSN": ["20"], "Result_time": ["2250-06-03T09:00:00Z"]})
        >>> compute_list_times(visits, {"rads": rads})
        shape: (2, 2)
        ┌─────┬─────────────────────┐
        │ MRN ┆ list_time           │
        │ --- ┆ ---                 │
        │ str ┆ str                 │
        ╞═════╪═════════════════════╡
        │ 1   ┆ 2200-01-09T00:00:00 │
        │ 2   ┆ 2250-06-04T00:00:00 │
        └─────┴─────────────────────┘

        Patient 1's second visit ends with a discharge reconstructed 3 days after its arrival (2200-01-08
        18:00), so the lists follow at the next midnight; patient 2's radiology result comes a day after
        their ED departure and moves the lists past it.
    """
    import polars as pl

    los = pl.col("Hosp_LOS").cast(pl.Float64, strict=False)
    discharge = pl.when(los >= 0).then(
        _parse("Arrival_time") + pl.duration(seconds=(los * 86400).cast(pl.Int64))
    )
    per_visit = [
        visits.lazy().select(
            "MRN",
            "CSN",
            pl.max_horizontal([_parse(c) for c in VISIT_TIMES] + [discharge]).alias("t"),
        )
    ]
    csn_to_mrn = visits.lazy().select("CSN", "MRN").unique()
    for name, frame in (csn_tables or {}).items():
        cols = CSN_TABLE_TIMES[name]
        latest = (
            frame.lazy()
            .select("CSN", pl.max_horizontal([_parse(c) for c in cols]).alias("t"))
            .group_by("CSN")
            .agg(pl.col("t").max())
        )
        per_visit.append(latest.join(csn_to_mrn, on="CSN", how="inner").select("MRN", "CSN", "t"))
    out = (
        pl.concat(per_visit, how="vertical")
        .drop_nulls(["MRN", "t"])
        .group_by("MRN")
        .agg(pl.col("t").max())
        .sort("MRN")
        .select(
            "MRN",
            (pl.col("t").dt.truncate("1d") + pl.duration(days=1))
            .dt.strftime(LIST_TIME_FORMAT)
            .alias("list_time"),
        )
    )
    return out.collect(engine="streaming")


def write_list_times(input_dir: Path, output_dir: Path) -> int:
    """Compute list times from the raw CSVs in ``input_dir`` and write ``output_dir/subject_list_time.csv``.

    Returns the number of patients written. The write is atomic (temporary file, then rename), so an
    interrupted run never leaves a truncated table behind for the next stage.
    """
    import polars as pl

    def scan(name: str, cols: tuple[str, ...]) -> Any:
        src = input_dir / f"{name}.csv"
        if not src.is_file():
            raise FileNotFoundError(
                f"No {name}.csv in {input_dir}. Point input_dir= at the directory holding the MC-MED CSVs."
            )
        return pl.scan_csv(src, infer_schema=False).select(*cols)

    visits = scan("visits", ("MRN", "CSN", "Hosp_LOS", *VISIT_TIMES))
    csn_tables = {name: scan(name, ("CSN", *cols)) for name, cols in CSN_TABLE_TIMES.items()}
    list_times = compute_list_times(visits, csn_tables)

    n_patients = visits.select(pl.col("MRN").n_unique()).collect().item()
    if list_times.height < n_patients:
        logger.warning(
            f"{n_patients - list_times.height} of {n_patients} patients have no parseable visit time; their "
            "past-medical-history and home-medication entries get no time and are dropped."
        )
    logger.info(f"Wrote the list time of {list_times.height} patients.")

    dest = output_dir / f"{OUTPUT_PREFIX}.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    list_times.write_csv(tmp)
    tmp.replace(dest)
    return list_times.height


def _main(cfg: Any) -> None:
    """Write ``subject_list_time.csv`` into the stage's output dir (worker 0 only)."""
    if cfg.worker != 0:
        return
    write_list_times(Path(cfg.input_dir), Path(cfg.stage_cfg.output_dir))


try:
    from MEDS_transforms.stages import Stage
except ModuleNotFoundError as error:  # pragma: no cover - depends on the environment
    if error.name != "MEDS_transforms":
        raise
    main = _main
else:
    main = Stage.register(main_fn=_main, stage_name=STAGE_NAME, is_metadata=False, default_config={})
