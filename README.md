# MC-MED MEDS Extraction ETL

[![PyPI - Version](https://img.shields.io/pypi/v/MC-MED-MEDS)](https://pypi.org/project/MC-MED-MEDS/)
[![tests](https://github.com/rvandewater/MC_MED_MEDS/actions/workflows/tests.yaml/badge.svg)](https://github.com/rvandewater/MC_MED_MEDS/actions/workflows/tests.yaml)
[![code-quality](https://github.com/rvandewater/MC_MED_MEDS/actions/workflows/code-quality-main.yaml/badge.svg)](https://github.com/rvandewater/MC_MED_MEDS/actions/workflows/code-quality-main.yaml)
![python](https://img.shields.io/badge/-Python_3.11--3.13-blue?logo=python&logoColor=white)
[![license](https://img.shields.io/badge/License-MIT-green.svg?labelColor=gray)](https://github.com/rvandewater/MC_MED_MEDS#license)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25602538.svg)](https://doi.org/10.5281/zenodo.25602538)

An ETL to extract the MC-MED (Multimodal Clinical Monitoring in the Emergency Department) dataset into the MEDS format. Built on [MEDS-Extract](https://github.com/mmcdermott/MEDS_extract).

## Usage

```bash
pip install MC-MED-MEDS
meds-extract-run spec=MC-MED output_dir=/path/to/output
```

This one command runs the ETL, makes each code's `unit` one String (see [Units](#units)), and then, as
its last step, fills the official ICD titles and parents into `metadata/codes.parquet` with
[suMEDS](https://github.com/rvandewater/SumMEDS) (installed with this package; see
[Enriching code metadata with suMEDS](#enriching-code-metadata-with-sumeds)). For the ETL without suMEDS, add
`skip_stages=[sumeds_enrich]`.

Raw data is downloaded automatically per the `sources:` block of the packaged configuration; set any
required credentials as environment variables (see below). To run against pre-staged raw data
instead, pass `do_download=false input_dir=/path/to/raw/data`.

The output directory will contain the extracted MEDS dataset (`data/` and `metadata/`, per the
[MEDS standard](https://medical-event-data-standard.github.io/)), with dataset name and version
provenance, the license and the dataset's PhysioNet page stamped in `metadata/dataset.json`
automatically.

Intermediate stage outputs are deleted after a successful run, by default: the spec sets
MEDS-Extract's `etl.cleanup_intermediates: true`, so a finished `/path/to/output` holds only `data/`,
`metadata/`, `.logs/` and `.meds_extract_run/`. A failed run keeps them, so the same command resumes
where it stopped, and the same command on a finished output still does nothing. To keep them (to look
at a stage's output; `/path/to/output/.logs/pipeline.log` keeps the stage logs either way), add
`"overrides=['cleanup_intermediates=false']"`. Cleanup never deletes raw data: a download into the
default `/path/to/output/.meds_extract_run/raw_input` stays, and `download_dest_dir=` elsewhere lets other
output directories reuse it.

## Dataset access

[MC-MED v1.0.1](https://physionet.org/content/mc-med/1.0.1/) (DOI
[10.13026/wvyw-g663](https://doi.org/10.13026/wvyw-g663)) is a **credentialed-access** PhysioNet
dataset: you need a credentialed PhysioNet account, the required CITI training, and a signed DUA
for the project. Export your PhysioNet credentials before running the ETL:

```bash
export DATASET_DOWNLOAD_USERNAME=... # your PhysioNet username
export DATASET_DOWNLOAD_PASSWORD=... # and password
meds-extract-run spec=MC-MED output_dir=/path/to/output download_dest_dir=/path/to/raw
```

Only the tabular CSVs the ETL reads are downloaded (`visits`, `orders`, `labs`, `rads`,
`numerics`, `meds`, `pmh`); the WFDB waveform tree is skipped. If you already have the files,
use `do_download=false input_dir=/path/to/mc-med/1.0.1`.

## What gets extracted

`subject_id` is MC-MED's `MRN`. Tables keyed only by visit (`CSN`) are joined to `visits.csv` to
obtain it, and every visit-scoped event carries its visit's `CSN` in an extra `hadm_id` column (useful
for linking back to the raw tables and the waveforms), listed under `raw_source_id_columns` in
`metadata/dataset.json`.

`hadm_id` is the name the MIMIC-IV ETL and the other MEDS ETLs give the hospital encounter
([alignEHR#55](https://github.com/rvandewater/alignEHR/issues/55)). In MC-MED a CSN ("Contact Serial
Number", "a unique visit identifier", [PhysioNet](https://physionet.org/content/mc-med/1.0.1/)) is the
ED visit together with any hospital admission that follows it: `visits.csv` gives the admission's
length (`Hosp_LOS`, "including post-ED admission") and its discharge disposition under the same CSN.
So `hadm_id` here is set for every ED visit, including those that end in discharge from the ED
without an admission; select admitted visits with the `HOSPITAL_ADMISSION//…` events if you need only
those. There is no ICU-stay id.

| Source table   | Event(s)                           | Code pattern                                                                                                   | Time                                                 | Value(s)                                     |
| -------------- | ---------------------------------- | -------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------- | -------------------------------------------- |
| `visits.csv`   | Demographics (static)              | `GENDER//…`, `RACE//…`, `ETHNICITY//…`                                                                         | —                                                    |                                              |
|                | Birth (estimated, one per patient) | `MEDS_BIRTH`                                                                                                   | mean of `Arrival_time − (Age + 0.5)` years           |                                              |
|                | Arrival, payor                     | `ED_ARRIVAL//{Means_of_arrival}`, `PAYOR//{Payor_class}`                                                       | `Arrival_time`                                       |                                              |
|                | Triage                             | `TRIAGE//ESI//{acuity}`, `TRIAGE//CHIEF_COMPLAINT//{complaint}`, `TRIAGE//{HR,RR,SPO2,SBP,DBP,TEMP}//{unit}`   | `Arrival_time`                                       | vitals as `numeric_value`                    |
|                | ED course                          | `ED_ROOMED`, `ED_DISPOSITION//{ED_dispo}`, `HOSPITAL_ADMISSION//{Admit_service}`, `ED_DEPARTURE`               | respective timestamp                                 | `ED_DEPARTURE`: ED LOS (hours)               |
|                | ED diagnoses                       | `ED_DIAGNOSIS//ICD//10CM//{code}`, `ED_DIAGNOSIS//ICD//9CM//{code}` (dotted)                                   | `Departure_time` (else `Dispo_time`)                 | first ICD-10 code: `text_value` = `Dx_name`  |
|                | Hospital discharge                 | `HOSPITAL_DISCHARGE//{DC_dispo}` (admitted visits only)                                                        | `Arrival_time + Hosp_LOS`, no earlier than departure | Hospital LOS (days)                          |
|                | In-hospital death                  | `MEDS_DEATH` (`DC_dispo` starting with `Expired`)                                                              | as hospital discharge (else ED departure)            |                                              |
| `orders.csv`   | Orders; medication administrations | `ORDER//{Order_type}//{Procedure_ID}`, `MEDICATION_ADMINISTRATION//{Procedure_ID}` (`Procedure_name` if no ID) | `Order_time`, `First_admin_time`                     |                                              |
| `labs.csv`     | Lab component results              | `LAB//{Component_name}//{Component_units}`                                                                     | `Result_time`                                        | `numeric_value` (parsed), `text_value` (raw) |
| `rads.csv`     | Radiology reports                  | `RADIOLOGY//{Study}`                                                                                           | `Result_time`                                        | `text_value`: impression                     |
| `numerics.csv` | Charted / monitor vitals           | `VITAL//{Measure}//{Chart,Monitor}`                                                                            | `Time`                                               | `numeric_value`                              |
| `pmh.csv`      | Past medical history               | `PMH//ICD//10CM//{code}`, `PMH//ICD//9CM//{code}` (dotted)                                                     | after the patient's last encounter (see below)       | `text_value`: `Noted_date`                   |
| `meds.csv`     | Home medication list               | `HOME_MEDICATION//START//{Med_ID}`, `HOME_MEDICATION//END//{Med_ID}`                                           | after the patient's last encounter (see below)       | `text_value`: `Entry_date`, `End_date`       |

Code descriptions (order names, medication names, PMH descriptions) are written to
`metadata/codes.parquet`; official ICD titles and parents come from suMEDS (see
[below](#enriching-code-metadata-with-sumeds)). Every other code gets a `_self` description that
restates it and names the MC-MED column it comes from, paraphrasing the column documentation on
the [PhysioNet page](https://physionet.org/content/mc-med/1.0.1/). The exceptions are the
slot-coded chief complaints and ED diagnoses (below): a code seen in two slots has two code
templates, which MEDS-Extract's metadata stage rejects, so only the first chief-complaint slot
carries metadata and the ED diagnoses carry none. ED diagnoses get their official ICD titles from
suMEDS. A chief complaint is described by its own text, the last part of its code
(`TRIAGE//CHIEF_COMPLAINT//ABCESS` → `ABCESS`), when it is listed first in at least one visit;
one that is never listed first stays undescribed (31 of 752 in the full release). A missing value in a categorical code component
(race, ethnicity, arrival mode, payor, acuity, order type, unit, admit service, dispositions)
becomes `UNK` rather than dropping the row. The CSVs write these as quoted empty strings (`""`),
which the config treats the same as null. The lab unit in a code is stripped of surrounding
whitespace; missing or blank is `UNK`. MEDS-Extract compares units the same way when it writes `unit`
(stripped, blanks dropped), so ` mg` and `mg` give one code.

### Units

Numeric codes also carry their `unit` in `metadata/codes.parquet`, so downstream tools read a code's
unit from one place. `unit` is a String: the unit of the code's numeric values, one per code,
written in [UCUM](https://ucum.org/) by suMEDS's `sumeds_normalize_units` post-stage (`degC` becomes
`Cel`, `mmHg` becomes `mm[Hg]`). The spelling as recorded stays in `unit_source_value`, a spelling
suMEDS does not know is kept as it is, and no code changes (`TRIAGE//TEMP//degC` keeps its name):

| Codes                                       | `unit` from                                                                                                                                                                                                                                                                      |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `LAB//...`                                  | `Component_units` (already the code's last segment), in UCUM; none for `//UNK`                                                                                                                                                                                                   |
| `VITAL//{Measure}//...`                     | the unit the [PhysioNet page](https://physionet.org/content/mc-med/1.0.1/) (Table 7) states per measure, as UCUM: `{beats}/min`, `{breaths}/min`, `%`, `mm[Hg]` (SBP, DBP, MAP), `[degF]`, `L/min` (LPM_O2); none for Perf, Pain and the HRV measures, which have no stated unit |
| `TRIAGE//{HR,RR,SPO2,SBP,DBP,TEMP}//{unit}` | the unit PhysioNet (Table 1) states (the code's last segment), as UCUM: `{beats}/min`, `{breaths}/min`, `%`, `mm[Hg]`, `Cel`                                                                                                                                                     |
| `ED_DEPARTURE`, `HOSPITAL_DISCHARGE//...`   | PhysioNet (Table 1), as UCUM: `h` (`ED_LOS`), `d` (`Hosp_LOS`)                                                                                                                                                                                                                   |

MEDS-Extract (since 0.9.0) writes `unit` as one String per code and fails if a code has more than
one unit. No MC-MED code does: lab units are part of the lab code, and every literal is fixed per
code. The first post-stage, suMEDS's shared `sumeds_link_unit_siblings`
([docs](https://github.com/rvandewater/suMEDS/blob/main/docs/unit_siblings.md)), links **unit
siblings**: lab codes of one component in two or more units (`LAB//{Component_name}//{unit}`) get
`LAB//{Component_name}` in their `parent_codes`, an in-dataset code, not a vocabulary code; so does
`LAB//{Component_name}//UNK` once the component also has a real unit. That stem gets a row of its own in
`codes.parquet` (no events carry it), with the siblings' shared description (each without its unit) and
vocabulary parents, if any, and no unit. With `link_single_units: true`, a lab code whose component
has a single unit gets its stem too. MC-MED uses the stage's default options otherwise: the stage could also
fill a missing unit from a unit stated in a code's description, but MC-MED's numeric codes have no
descriptions from the release, so no `description_unit_pattern` is set and none is filled. The
post-stages run in this order: `sumeds_link_unit_siblings`, `sumeds_normalize_units`, `sumeds_enrich`.

### Modelling choices and caveats

- **Timestamps** are shifted per patient into 2150–2350 by the dataset authors. They are parsed
  leniently against several ISO-8601 layouts. Rows matching none are dropped, and MEDS-Extract logs
  a WARNING with the count, so check the logs of your first full run. These per-event warnings are
  in `$OUTPUT_DIR/.logs/pipeline.log` (and in `$OUTPUT_DIR/convert_to_MEDS_events/.logs/` when the
  stage dirs are kept with `"overrides=['cleanup_intermediates=false']"`), not in the runner's own
  output. In v1.0.1 every
  timestamp matches the first layout, so every dropped row is one whose time is missing.
- **Triage** has no timestamp of its own and is placed at ED arrival.
- **Birth** is estimated: MC-MED has no birth date, only `Age`, a whole number of years at each visit
  that the dataset authors perturbed by a uniform random number from −2 to 2 drawn anew for every visit,
  then clipped to 18–90 ([Kansal et al. 2025](https://doi.org/10.1038/s41597-025-05419-5), Methods →
  Deidentification and Technical Validation). Timestamps are shifted once per patient, so each visit gives
  its own estimate, `Arrival_time − (Age + 0.5)` years (a year is 365.2425 days; the 0.5 puts the birth
  halfway through the year of age), and `MEDS_BIRTH` is their mean over the patient's visits. The noise
  (standard deviation about 1.4 years per visit) shrinks with the number of visits, but a single-visit
  patient's birth is only accurate to a few years. Ages of 18 and 90 may be clipped and are left out unless
  the patient has no other age; a patient with only those has a bound rather than an estimate (at least 18,
  or at most 90, at their visits). Ages computed from `MEDS_BIRTH` therefore differ from the `Age` recorded
  at a visit by up to a few years. Every patient gets one `MEDS_BIRTH`, and it has no `hadm_id`.
- **Deaths** are in-hospital only. MC-MED records a death as a hospital discharge disposition
  starting with `Expired`, and no death registry is linked, so deaths after discharge are not
  captured and a subject without `MEDS_DEATH` is not known to be alive. `MEDS_DEATH` is placed at
  the reconstructed hospital discharge time (see below), or at ED departure for the few death
  visits without a `Hosp_LOS`. `MEDS_DEATH` is not always a subject's last event: like the
  discharge time, it is only accurate to about a day, so some in-stay vitals, labs or orders come
  after it (typically a few hours), and the source data has a few patients with a later ED visit
  after their death.
- **Several values in one field.** `Dx_ICD10` and `Dx_ICD9` can hold up to 4 codes (joined by
  `", "`), and `CC` up to 8 chief complaints (joined by `","` or `", "`). Each value becomes its own
  event. MEDS-Extract cannot turn one row into a variable number of events, so the config has fixed
  slots (`ed_diagnosis_icd10_1` … `_4`, `triage_chief_complaint_1` … `_8`). Empty slots produce a
  null code and are dropped; the per-event WARNINGs count those as "with null code", which is
  expected. A field with more values than slots would lose the extra ones; MC-MED v1.0.1 has none.
- **ED diagnosis names.** `Dx_name` is the EHR's own name for the visit's diagnosis and varies for
  one ICD-10 code, so it is the `text_value` of the visit's first ICD-10 event rather than a code
  description.
- **Past medical history** codes are written without the dot in `pmh.csv` (`CodeType` `Dx10` /
  `Dx9`). The ETL restores the dot (after the 3rd character, or the 4th for ICD-9 E codes), so past
  and ED diagnoses share one layout, e.g. `E119` → `PMH//ICD//10CM//E11.9`.
- **Hospital discharge** has no timestamp in MC-MED. It is reconstructed as
  `Arrival_time + Hosp_LOS` days, assuming `Hosp_LOS` covers the whole encounter, ED stay included.
  `Hosp_LOS` is a whole number of days (0 for about 4% of admissions), so the time is clamped to no
  earlier than ED departure. It is still only accurate to about a day: in-stay vitals, labs or
  orders can occur after it.
- **Past-medical-history and home-medication lists are placed after the patient's last encounter**
  ([#28](https://github.com/rvandewater/MC_MED_MEDS/issues/28)). `pmh.csv` and `meds.csv` are one list per
  patient: PhysioNet links them to the visits by `MRN` only and gives no extraction time or visit for them
  (`Active` says whether the patient "was thought to be using the medication at the time of the visit").
  Each entry has its own date (`Noted_date`; `Entry_date`, `End_date`), but the list was taken at the
  patient's last visit: in v1.0.1 almost no home-medication `Entry_date` (under 0.01%) falls on or after the
  patient's last ED arrival day, while 13.5% fall inside an earlier visit, and entries dated inside a visit
  exist only for patients who came back. Placed at their own dates, as up to 0.4.0, the entries let the
  inputs at a visit tell whether the patient returns: on the 0.4.0 build, 35% of hospital discharges whose
  patient came back to the ED within a year had a home-medication entry dated during that stay, against
  under 0.1% of the discharges of patients who never came back (41% against 12% for a past-medical-history
  entry dated after the arrival day). Every `PMH//…` and `HOME_MEDICATION//…` event is therefore placed at
  the patient's **list time**, 00:00 of the day after the latest time of any other event of the patient
  (arrival, rooming, disposition, admission, departure, reconstructed discharge, orders, administrations,
  labs, radiology and vitals), so no prediction made at one of the patient's events sees the lists. Placing
  them at the last visit's arrival instead would mark that visit as the last one. The entry's own date, as
  recorded (shifted, `%Y-%m-%d`), is kept as the event's `text_value`; it is not a time and says nothing
  about when the entry was known. The 2150-01-01 placeholder for a missing `Noted_date` (Kansal et al. 2025,
  Technical Validation) gives no `text_value`. `HOME_MEDICATION//START//…` is written where the entry has an
  `Entry_date` (when it was recorded, not `Start_date`), and `HOME_MEDICATION//END//…` where it has an
  `End_date`. The list time comes from the `mcmed_list_time` pre-stage (see
  [How this package works](#how-this-package-works)).
- **Not extracted:** waveforms and `waveform_summary.csv`, the next-visit outcome columns
  (`Hours_to_next_visit`, `Dispo_class_next_visit`; these follow from the next visit's events), and
  the lab panel-level fields (`Display_name`, `Abnormal`, normal ranges).
- **Splits:** MEDS-Extract draws its own random subject-level splits. To use MC-MED's provided
  `split_random_*` / `split_chrono_*` files instead, convert them to a `{split: [subject_ids]}`
  JSON and pass it via `external_splits_json_fp`.

### Enriching code metadata with suMEDS

ICD vocabulary work lives in [suMEDS](https://github.com/rvandewater/SumMEDS) rather than in this
ETL. The package ships the rules for it,
[`src/MC_MED_MEDS/sumeds_rules.yaml`](src/MC_MED_MEDS/sumeds_rules.yaml), registered in
suMEDS's `sumeds.rules` entry-point group under the same name as the MEDS-Extract spec, `MC-MED`.
The spec declares suMEDS's `sumeds_enrich` stage after the canonical pipeline
(`etl.post_stages`, after suMEDS's `sumeds_link_unit_siblings` and `sumeds_normalize_units`), so `meds-extract-run spec=MC-MED` enriches the finished
`metadata/codes.parquet` in place, and it stays valid MEDS code metadata. `--rules MC-MED` works
for any suMEDS command. By default the ICD data comes from suMEDS's ontology packs, fetched from
GitHub on first use and cached; no Athena download is needed.

**Was a build enriched?** `metadata/dataset.json` records it under `sumeds_enrichment`:
`"enriched": true`, with the rules, the suMEDS version and the coverage. Enrichment is on by default,
and a failed enrichment (for example, on a server without internet access) does not fail the ETL:
`metadata/codes.parquet` is left as the ETL wrote it, `dataset.json` records `"enriched": false`
with the error, and the exit code is still 0. The warning, with the command that finishes the
enrichment, is in `$OUTPUT_DIR/.logs/pipeline.log`, not on the console. Running `meds-extract-run`
again does not retry it (the stage is marked done); enrich the build afterwards, with the same
rules and options, with:

```bash
suMEDS-enrich /path/to/output
# Without internet access, from a copy of the sumeds-ontologies packs directory:
suMEDS-enrich /path/to/output --ontology-source /path/to/sumeds-ontologies/ontologies --offline
```

Options of the stage are set at run time through `overrides=`; the `++` is needed because the
overrides reach every stage of the pipeline:

```bash
# Skip the enrichment (the plain ETL):
meds-extract-run spec=MC-MED output_dir=/path/to/output skip_stages=[sumeds_enrich]
# Make a failed enrichment fail the run (exit code 1) instead of a warning:
meds-extract-run spec=MC-MED output_dir=/path/to/output "overrides=['++stage_cfg.strict=true']"
# Use a local copy of the packs (or set SUMEDS_ONTOLOGY_SOURCE=/path/to/packs):
meds-extract-run spec=MC-MED output_dir=/path/to/output \
	"overrides=['++stage_cfg.ontology_source=/path/to/sumeds-ontologies/ontologies']"
# Also look codes up in your own OHDSI Athena download:
meds-extract-run spec=MC-MED output_dir=/path/to/output "overrides=['++stage_cfg.athena_csv=/path/to/athena']"
```

**On a cluster whose compute nodes have no internet access**, fill a cache on shared storage once,
from a login node, then run the ETL offline on the compute nodes with the same cache:

```bash
export XDG_CACHE_HOME=/shared/project/cache
# On a login node:
suMEDS-enrich --prefetch --rules MC-MED
# On a compute node:
meds-extract-run spec=MC-MED output_dir=/path/to/output "overrides=['++stage_cfg.offline=true']"
```

The rules validate the `ED_DIAGNOSIS//ICD//10CM//…`, `ED_DIAGNOSIS//ICD//9CM//…`, `PMH//ICD//10CM//…` and
`PMH//ICD//9CM//…` codes against suMEDS's versioned ICD-10-CM and ICD-9-CM data (built from the
CDC/NCHS and CMS files). They add the official title where a code has none, and the ICD code
itself and its vocabulary ancestors as `parent_codes`. `parent_names` maps each of those to its
official title, so a past-medical-history code that keeps its `pmh.csv` description still carries
the official one. `parent_codes` also gets the nearest ancestor that is itself a code of the same
family (ED diagnoses and past medical history are linked separately); its description is in its
own row, so it has no `parent_names` entry. The same rules work with
`suMEDS … --rules …` to build a privacy-masked code catalog of the output.

## Summary statistics

[`tests/regression/full_summary_stats.json`](tests/regression/full_summary_stats.json) is a
[meds_summary_stats](https://github.com/Medical-Event-Data-Standard/meds_summary_stats) fingerprint of
the MEDS dataset this ETL builds from the full MC-MED 1.0.1 release with
`meds-extract-run spec=MC-MED`, so its code-metadata coverage includes the suMEDS enrichment. It covers
subject, event and measurement counts, digests of the code vocabulary, per-subject, value and time
distributions, code-metadata coverage, the splits and the schema. It names no code and reports no
cell of fewer than 20 subjects and no minimum or maximum, which is what makes it safe to publish.
Because it is committed next to the ETL, its diff shows what an ETL change did to the output, and
two ETL versions can be compared without access to the data.

Regenerate it in every pull request that changes the output, from a build of that branch:

```bash
# Build the release with this checkout, then summarize it
scripts/summary_stats.sh full --input-dir $RAW_INPUT_DIR
# Or summarize a build of this checkout you already have
scripts/summary_stats.sh full --meds-dir $MEDS_OUTPUT_DIR
```

Both print how the statistics changed against the committed baseline before overwriting it. Add
`--compare` to check a build without writing anything; it exits 1 when
[`tests/regression/policy.yaml`](tests/regression/policy.yaml) flags an error. Rebuilding the same
commit reproduces the baseline exactly, so any finding is a change in the output. CI cannot rebuild the
credentialed release, so the [Summary stats workflow](.github/workflows/summary-stats.yaml) only warns
when a pull request changes `src/` (the config or the suMEDS rules) without regenerating the
baseline. A MEDS-Extract, suMEDS or polars upgrade can also move the output, so check it with
`--compare`.

## How this package works

This is a *config-first* ETL package: its substance is
[`src/MC_MED_MEDS/configs/event_configs.yaml`](src/MC_MED_MEDS/configs/event_configs.yaml),
a MESSY (MEDS-Extract Specification Syntax YAML) file declaring where the raw data lives
(`sources:`) and how its rows map to MEDS events. The `MEDS_extract.pipelines` entry point in
`pyproject.toml` registers that file under the name `MC-MED`, and MEDS-Extract's
generic runner (`meds-extract-run`) does everything else: staged download, the canonical extraction
pipeline, and provenance stamping. See the
[MEDS-Extract documentation](https://github.com/mmcdermott/MEDS_extract) for the MESSY format and
runner details.
The two steps MESSY cannot express, which reduce raw tables to one row per patient, are pre-stages the MESSY
file declares in `etl.pre_stages` and `MEDS_transforms.stages` entry points register. They write tables the
MESSY file reads, and leave the raw files untouched:

- `mcmed_subject_birth`
  ([`src/MC_MED_MEDS/mcmed_subject_birth.py`](src/MC_MED_MEDS/mcmed_subject_birth.py)) reduces `visits.csv`
  to one estimated birth time per patient (see [Modelling choices](#modelling-choices-and-caveats)), the
  `subject_birth` table;
- `mcmed_list_time` ([`src/MC_MED_MEDS/mcmed_list_time.py`](src/MC_MED_MEDS/mcmed_list_time.py)) reduces
  the visit-scoped tables to the time each patient's past-medical-history and home-medication lists are
  placed at, the `subject_list_time` table that `pmh` and `meds` join.

The MESSY file also declares suMEDS's `sumeds_link_unit_siblings`, `sumeds_normalize_units` and
`sumeds_enrich` stages in `etl.post_stages`,
and a second entry point registers [`src/MC_MED_MEDS/sumeds_rules.yaml`](src/MC_MED_MEDS/sumeds_rules.yaml) with
suMEDS under the same name, which is all the stage needs to enrich the output.

## Development

```bash
uv sync --all-groups
uv run pre-commit install
uv run pytest tests/ -v
```

See [`CONTRIBUTORS.md`](CONTRIBUTORS.md) for the contribution guidelines, the checks, regenerating the
summary-stats baseline, and releasing.

The test suite validates offline that the packaged MESSY file is registered and parses, then runs
the full pipeline end to end on a tiny, entirely synthetic dataset with MC-MED's documented column
layout and the quirks of the real files (`tests/conftest.py`, `tests/test_e2e_synthetic.py`), and
checks that the packaged suMEDS rules match the codes it writes (`tests/test_sumeds_rules.py`) and
that `meds-extract-run spec=MC-MED` enriches them, offline against a tiny synthetic ontology pack, that a
failed enrichment keeps the plain output and can be retried, and that `skip_stages=[sumeds_enrich]` gives the
plain ETL (`tests/test_run_with_enrichment.py`). No real MC-MED data is used in CI.

To release, bump `project.version` in `pyproject.toml` with `uv version --bump minor|patch|major` in a pull
request, merge it into `main`, and push a tag with the new version. The tag push uploads the version to PyPI
(through a [PyPI trusted publisher](https://docs.pypi.org/trusted-publishers/)) and creates its GitHub Release;
see [`CONTRIBUTORS.md`](CONTRIBUTORS.md#releasing). Zenodo archives each GitHub
Release ([`.zenodo.json`](.zenodo.json) holds its metadata); see [Citation](#citation).

This repository was generated from the
[ETL_MEDS_Template](https://github.com/Medical-Event-Data-Standard/ETL_MEDS_Template) copier
template; run `uvx copier update` (with a clean git tree) to pull in template improvements.

## Breaking changes

### 0.5.0 (2026-12-23)

- **Past-medical-history and home-medication events are placed after the patient's last encounter**
  ([#28](https://github.com/rvandewater/MC_MED_MEDS/issues/28),
  [MEDS-DEV#689](https://github.com/Medical-Event-Data-Standard/MEDS-DEV/issues/689)). Every `PMH//…` and
  `HOME_MEDICATION//…` event is now at the patient's list time, 00:00 of the day after their latest other
  event, instead of at `Noted_date`, `Entry_date` or `End_date`, which revealed whether a patient comes back
  (see [Modelling choices](#modelling-choices-and-caveats)). This includes the 47 past-medical-history
  entries (in v1.0.1) whose missing `Noted_date` the release writes as 2150-01-01, the dataset authors'
  placeholder, which put them at the start of the shifted timeline, decades before the patient's visits.
  Codes and the number of events are unchanged; the recorded date is now the event's `text_value`
  (`%Y-%m-%d`; none for the placeholder). Tasks predicting at or before a patient's last event no longer see
  these lists in their inputs, so a history criterion built on `PMH//…` or `HOME_MEDICATION//…` matches
  nothing before such a prediction time. A new pre-stage, `mcmed_list_time`, computes the list time. To
  migrate, nothing is needed to stay leak-free; to reproduce the old, leaking placement for analysis only,
  take the event time from `text_value`.

- **`AGE` is replaced by one estimated `MEDS_BIRTH` per patient**
  ([#25](https://github.com/rvandewater/MC_MED_MEDS/issues/25)). The per-visit `AGE` events (and their
  `codes.parquet` row) are gone; each patient instead gets one `MEDS_BIRTH`, the mean over their visits
  of `Arrival_time − (Age + 0.5)` years (see [Modelling choices](#modelling-choices-and-caveats)), so MEDS
  tools that compute age from the birth code now work on MC-MED. A new pre-stage, `mcmed_subject_birth`,
  computes it, so the package now ships a little Python besides the MESSY file. To migrate, compute age at
  an event as `(time − birth) / 365.2425 days` from the subject's `MEDS_BIRTH`; this is the averaged
  estimate, not the perturbed age recorded at that visit, which is no longer in the output.

### 0.4.0 (2026-11-27)

- **Chief-complaint codes get a description in `codes.parquet`**
  ([#23](https://github.com/rvandewater/MC_MED_MEDS/issues/23)): the complaint text, the last
  part of the code (`TRIAGE//CHIEF_COMPLAINT//ABCESS` → `ABCESS`), for every complaint listed
  first in at least one visit (721 of 752 in the full release). Those codes also gain a
  `code_template`. Codes and events are unchanged, so nothing breaks and nothing needs migrating.

### 0.3.0 (2026-11-20)

- Rebuilt on the full release; `tests/regression/full_summary_stats.json` regenerated.

- **`unit` in `metadata/codes.parquet` is written in UCUM**, by suMEDS's `sumeds_normalize_units`
  post-stage (`degC` becomes `Cel`, `mmHg` becomes `mm[Hg]`), and the new column `unit_source_value` keeps the spelling
  the release records. A spelling suMEDS does not know is kept as it is. Codes and events are
  unchanged; only the `unit` column of `codes.parquet` changes. To migrate, read
  `unit_source_value` where you read `unit` before.

- **ICD codes name the vocabulary and its edition apart, `ICD//<edition>//<code>`.** The ED and
  past-medical-history diagnoses were `ED_DIAGNOSIS//ICD10CM//<code>`, `ED_DIAGNOSIS//ICD9CM//<code>`,
  `PMH//ICD10CM//<code>` and `PMH//ICD9CM//<code>`; they are now `ED_DIAGNOSIS//ICD//10CM//<code>`,
  `ED_DIAGNOSIS//ICD//9CM//<code>`, `PMH//ICD//10CM//<code>` and `PMH//ICD//9CM//<code>`, the layout
  every MEDS ETL of this family uses for ICD. The code after the edition is unchanged (dotted), and so
  are its `ICD10CM//…` and `ICD9CM//…` parents. To migrate, rename codes with the regex
  `^(ED_DIAGNOSIS|PMH)//ICD(10|9)CM//` → `\1//ICD//\2CM//`.

- **The unit in a lab code is stripped of surrounding whitespace, and a blank one is `UNK`**
  (`LAB//{Component_name}//{Component_units}`). Before, an empty unit was already `UNK`, but a padded
  one (` mg`) gave a code of its own and a whitespace-only one gave a code ending in whitespace, with
  no `unit`. No output change on the synthetic data; codes change only where a unit was padded or
  blank. To migrate, strip the last part of an old lab code, and write `UNK` where it is then empty:
  `^(LAB//.+?//)\s*(\S(?:.*\S)?)?\s*$` → `\1\2`.

- **`codes.parquet` gains unit-free stem rows and stem parents for single-unit codes**
  ([#20](https://github.com/rvandewater/MC_MED_MEDS/pull/20)). suMEDS's `sumeds_link_unit_siblings` now runs with `link_single_units: true`:
  every code that ends in its unit gets the code without the unit (its stem) as its last
  `parent_codes` entry, and the stem gets a row of its own (no unit, no events), also when the
  item has a single unit (`LAB//{Component_name}//{unit}` gets `LAB//{Component_name}`). Before, only items recorded in two or more units did.
  Events are unchanged. On a synthetic (MESSY-synth) build of all the unreleased changes, 4 single-unit codes (1 `TRIAGE`, 3 `LAB`) gain a stem parent and 4 stem rows are added. To migrate, nothing is needed unless a tool expects every
  `codes.parquet` row to have events: drop the stem rows (no `code_template`, no `unit`), or
  ignore a parent that is the code without its last `//` component.

- **`csn` is renamed `hadm_id`.** The column holds the same value as before, the visit's `CSN`, on the
  same events, and is still the one `raw_source_id_columns` entry in `metadata/dataset.json`. Event
  rows and codes are otherwise unchanged. `hadm_id` is the name the MIMIC-IV ETL and the other MEDS
  ETLs give the hospital encounter ([alignEHR#55](https://github.com/rvandewater/alignEHR/issues/55));
  here it is the ED visit and any admission that follows it. To migrate, rename the column:
  `pl.col("csn")` → `pl.col("hadm_id")`, or, for output written before the change,
  `df.rename({"csn": "hadm_id"})`.

- **Home medication entries are `HOME_MEDICATION//START//<Med_ID>` and `HOME_MEDICATION//END//<Med_ID>`**
  ([alignEHR#53](https://github.com/rvandewater/alignEHR/issues/53)). The entry was the unmarked
  `HOME_MEDICATION//<Med_ID>` and its end `HOME_MEDICATION_END//<Med_ID>`. Both now name the token in the second
  part, the spelling all MEDS ETLs move to for the two ends of an interval, so a start pairs with its end by
  swapping `START` for `END`. Events, times and code metadata are otherwise unchanged.

  | Old                             | New                                |
  | ------------------------------- | ---------------------------------- |
  | `HOME_MEDICATION//<Med_ID>`     | `HOME_MEDICATION//START//<Med_ID>` |
  | `HOME_MEDICATION_END//<Med_ID>` | `HOME_MEDICATION//END//<Med_ID>`   |

  To migrate, rewrite old codes with the regexes `^HOME_MEDICATION_END//` → `HOME_MEDICATION//END//`, then
  `^HOME_MEDICATION//(?!START//|END//)` → `HOME_MEDICATION//START//`, in that order.

- **Intermediate stage outputs are no longer kept.** Up to 0.2.0, a run left each stage's output in
  `<output_dir>/<stage>/` (`convert_to_parquet/`, `convert_to_MEDS_events/`, `sumeds_enrich/`, …). The spec now sets MEDS-Extract's
  `etl.cleanup_intermediates: true`, so a successful run deletes those directories and keeps only
  `data/`, `metadata/`, `.logs/` and `.meds_extract_run/`. The MEDS data and metadata are
  unchanged. To migrate, add `"overrides=['cleanup_intermediates=false']"` to `meds-extract-run`
  wherever you read a stage directory after the run.

## Citation

If you use this ETL, cite this software and the dataset you built with it.

**This ETL.** Every GitHub release of this repository is archived on [Zenodo](https://zenodo.org/); the DOI
[10.5281/zenodo.25602538](https://doi.org/10.5281/zenodo.25602538) covers all versions and always resolves to the
latest one. GitHub's *Cite this repository* button reads [`CITATION.cff`](CITATION.cff).

```bibtex
@software{vandewater2026mcmedmeds,
  author = {van de Water, Robin},
  title = {{MC-MED-MEDS}: a {MEDS-Extract} {ETL} for {MC-MED}},
  year = {2026},
  publisher = {Zenodo},
  doi = {10.5281/zenodo.25602538},
  url = {https://doi.org/10.5281/zenodo.25602538}
}
```

**MC-MED**, as its [PhysioNet page](https://physionet.org/content/mc-med/1.0.1/) asks: the dataset, the original
publication and PhysioNet's standard citation.

- Kansal, A., Chen, E., Jin, B. T., Rajpurkar, P., & Kim, D. (2025). Multimodal Clinical Monitoring in the Emergency Department (MC-MED) (version 1.0.1). PhysioNet. RRID:SCR_007345. <https://doi.org/10.13026/wvyw-g663>
- Kansal, A., Chen, E., Jin, B. T., Rajpurkar, P., & Kim, D. A. (2025). MC-MED, multimodal clinical monitoring in the emergency department. Scientific Data, 12, 1094. <https://doi.org/10.1038/s41597-025-05419-5>
- Pollard, T., Moody, B. E., Lehman, L., Gow, B., Fernandes, C., Xie, C., Johnson, A., Mark, R. G., & Heldt, T. (2026). PhysioNet as a global platform for biomedical research. Nature Health, 1(8), 792–795. <https://doi.org/10.1038/s44360-026-00096-z>

```bibtex
@misc{kansal2025mcmeddata,
  author = {Kansal, Aman and Chen, Emma and Jin, Boyang Tom and Rajpurkar, Pranav and Kim, David},
  title = {Multimodal Clinical Monitoring in the Emergency Department ({MC-MED})},
  howpublished = {PhysioNet},
  note = {Version 1.0.1. RRID:SCR\_007345},
  year = {2025},
  doi = {10.13026/wvyw-g663},
  url = {https://doi.org/10.13026/wvyw-g663}
}

@article{kansal2025mcmed,
  author = {Kansal, Aman and Chen, Emma and Jin, Boyang Tom and Rajpurkar, Pranav and Kim, David A.},
  title = {{MC-MED}, multimodal clinical monitoring in the emergency department},
  journal = {Scientific Data},
  volume = {12},
  pages = {1094},
  year = {2025},
  doi = {10.1038/s41597-025-05419-5}
}

@article{pollard2026physionet,
  author = {Pollard, Tom and Moody, Benjamin and Lehman, Li-wei and Gow, Brian and Fernandes, Chrystinne and Xie, Chen and Johnson, Alistair and Mark, Roger and Heldt, Thomas},
  title = {{PhysioNet} as a global platform for biomedical research},
  journal = {Nature Health},
  volume = {1},
  number = {8},
  pages = {792--795},
  year = {2026},
  doi = {10.1038/s44360-026-00096-z}
}
```
