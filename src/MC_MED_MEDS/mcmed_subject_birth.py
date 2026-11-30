"""The ``mcmed_subject_birth`` pre-stage: one estimated birth time per patient, from ``visits.csv``.

MC-MED has no birth date. ``visits.csv`` gives only ``Age``, the patient's age in whole years at each
visit, which the dataset authors perturbed by adding a uniformly random number from {-2, ..., 2}, drawn
anew for every visit, and then clipped to [18, 90] (Kansal et al., Sci Data 12, 1094 (2025), Methods >
Deidentification and Technical Validation). Timestamps are shifted once per patient, so the time between
a patient's visits is kept.

Each visit therefore gives its own estimate of the birth time, ``Arrival_time - (Age + 0.5) years``: the
``+ 0.5`` puts the birth halfway through the year of age the visit reports, and a year is 365.2425 days.
This stage averages those estimates over the patient's visits, which shrinks the perturbation (standard
deviation sqrt(2) years per visit) by the square root of the number of visits. An ``Age`` of 18 or 90
may be clipped, so those visits are left out when the patient has a visit with any other age; a patient
with only such visits gets the average of those (a bound rather than an estimate: at least 18, or at
most 90, at their visits).

MESSY cannot reduce a table over its own rows, so this MEDS-Transforms stage, declared under
``etl.pre_stages`` in the MESSY file, writes the result as a table of its own,
``<output_dir>/subject_birth.parquet`` (``MRN``, ``birth_time``, ``n_visits``, ``ages_clipped``, all
strings, as a csv source would be read). ``convert_to_parquet`` finds it there (MEDS-Extract's
``input_overlay_dirs``), and the MESSY file's ``subject_birth`` table turns each row into one
``MEDS_BIRTH`` event. The raw tree is never modified.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

STAGE_NAME = "mcmed_subject_birth"
OUTPUT_PREFIX = "subject_birth"
SECONDS_PER_YEAR = 31_556_952  # 365.2425 days
# The ISO-8601 layouts the MESSY file accepts for visit timestamps, tried in order.
ARRIVAL_FORMATS = (
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S%.fZ",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S%.f",
)
MIN_AGE, MAX_AGE = 18, 90  # the dataset authors' clipping bounds
BIRTH_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


def estimate_births(visits: Any) -> Any:
    """Estimate one birth time per ``MRN`` from the visits' ``Age`` and ``Arrival_time``.

    Args:
        visits: A polars ``LazyFrame`` or ``DataFrame`` with string columns ``MRN``, ``Age`` and
            ``Arrival_time``, as read from ``visits.csv``.

    Returns:
        A ``DataFrame`` with one row per patient that has at least one visit with a parseable age and
        arrival time, sorted by ``MRN``, with string columns ``MRN``, ``birth_time``
        (``%Y-%m-%dT%H:%M:%S``), ``n_visits`` (the visits averaged) and ``ages_clipped`` (``"true"``
        when every averaged visit has an age of 18 or 90).

    Examples:
        >>> import polars as pl
        >>> visits = pl.DataFrame({
        ...     "MRN": ["1", "1", "2", "3", "3"],
        ...     "Age": ["40", "42", "90", "18", "25"],
        ...     "Arrival_time": [
        ...         "2200-01-01T00:00:00Z", "2200-01-01T00:00:00Z", "2250-06-01 12:00:00",
        ...         "2300-01-01T00:00:00Z", "2300-01-01T00:00:00Z",
        ...     ],
        ... })
        >>> estimate_births(visits)
        shape: (3, 4)
        ┌─────┬─────────────────────┬──────────┬──────────────┐
        │ MRN ┆ birth_time          ┆ n_visits ┆ ages_clipped │
        │ --- ┆ ---                 ┆ ---      ┆ ---          │
        │ str ┆ str                 ┆ str      ┆ str          │
        ╞═════╪═════════════════════╪══════════╪══════════════╡
        │ 1   ┆ 2158-07-02T10:28:12 ┆ 2        ┆ false        │
        │ 2   ┆ 2159-12-01T01:17:24 ┆ 1        ┆ true         │
        │ 3   ┆ 2274-07-02T07:35:24 ┆ 1        ┆ false        │
        └─────┴─────────────────────┴──────────┴──────────────┘

        Patient 1's two visits on the same day report 40 and 42, so the birth is 41.5 years before.
        Patient 3's age of 18 may be clipped and is left out in favour of the 25.
    """
    import polars as pl

    arrival = pl.coalesce(
        [pl.col("Arrival_time").str.strptime(pl.Datetime("us"), fmt, strict=False) for fmt in ARRIVAL_FORMATS]
    )
    age = pl.col("Age").cast(pl.Float64, strict=False)
    per_visit = (
        visits.lazy()
        .select(
            "MRN",
            (arrival.dt.epoch("s") - (age + 0.5) * SECONDS_PER_YEAR).alias("birth_s"),
            ((age <= MIN_AGE) | (age >= MAX_AGE)).alias("clipped"),
        )
        .drop_nulls(["MRN", "birth_s"])
    )
    # Use a patient's unclipped visits when they have any, otherwise all of their visits.
    used = per_visit.filter(~pl.col("clipped") | pl.col("clipped").all().over("MRN"))
    births = (
        used.group_by("MRN")
        .agg(
            pl.col("birth_s").mean().round().cast(pl.Int64).alias("birth_s"),
            pl.len().alias("n_visits"),
            pl.col("clipped").all().alias("ages_clipped"),
        )
        .sort("MRN")
        .select(
            "MRN",
            pl.from_epoch("birth_s", time_unit="s").dt.strftime(BIRTH_TIME_FORMAT).alias("birth_time"),
            pl.col("n_visits").cast(pl.String),
            pl.col("ages_clipped").cast(pl.String).str.to_lowercase(),
        )
    )
    return births.collect()


def write_births(input_dir: Path, output_dir: Path) -> int:
    """Estimate births from ``input_dir/visits.csv`` and write ``output_dir/subject_birth.parquet``.

    Returns the number of patients written. The write is atomic (temporary file, then rename), so an
    interrupted run never leaves a truncated table behind for the next stage.
    """
    import polars as pl

    src = input_dir / "visits.csv"
    if not src.is_file():
        raise FileNotFoundError(
            f"No visits.csv in {input_dir}. Point input_dir= at the directory holding the MC-MED CSVs."
        )
    visits = pl.scan_csv(src, infer_schema=False).select("MRN", "Age", "Arrival_time")
    births = estimate_births(visits)

    n_patients = visits.select(pl.col("MRN").n_unique()).collect().item()
    if births.height < n_patients:
        logger.warning(
            f"{n_patients - births.height} of {n_patients} patients have no visit with a parseable Age "
            "and Arrival_time and get no MEDS_BIRTH."
        )
    n_clipped = births.filter(pl.col("ages_clipped") == "true").height
    logger.info(
        f"Estimated a birth time for {births.height} patients; {n_clipped} have only clipped ages (18 or 90)."
    )

    dest = output_dir / f"{OUTPUT_PREFIX}.parquet"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    births.write_parquet(tmp)
    tmp.replace(dest)
    return births.height


def _main(cfg: Any) -> None:
    """Write ``subject_birth.parquet`` into the stage's output dir (worker 0 only)."""
    if cfg.worker != 0:
        return
    write_births(Path(cfg.input_dir), Path(cfg.stage_cfg.output_dir))


try:
    from MEDS_transforms.stages import Stage
except ModuleNotFoundError as error:  # pragma: no cover - depends on the environment
    if error.name != "MEDS_transforms":
        raise
    main = _main
else:
    main = Stage.register(main_fn=_main, stage_name=STAGE_NAME, is_metadata=False, default_config={})
