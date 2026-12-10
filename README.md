# HydroChem DataLab

A provenance-first workbench for hydrochemical water-sample analysis —
import → verify → charge-balance error (CBE) → results and export, with every
number traceable to its inputs and declarations.

## Statement of need

Groundwater and surface-water chemistry data are still commonly processed in
ad-hoc spreadsheets, where unit errors propagate silently, derived values
become indistinguishable from primary measurements, and quality checks are
skipped or report a pass where the data cannot actually support a judgement.
HydroChem DataLab provides the full routine workflow in one local application
while enforcing an auditable chain from the raw table to the reported result.

## Features

- **Fixed, guided workflow** — create a project, import an Excel batch, verify
  field mapping, units and sources, compute CBE, run QC/diagnostics, export.
- **Source-nature declarations with anti-fabrication rules** — every column is
  declared as measured, formula-derived, or unverified; a column containing
  spreadsheet formulas cannot be declared as measured data, and unverified
  columns cannot be formally submitted.
- **Hashed revision chain and append-only audit trail** — corrections and
  revocations are new revisions; original records are never rewritten.
- **QC rule checks** — measured TDS vs. calculated ion sum, TDS/EC ratio, and
  EC vs. cation-sum ratio; checks with insufficient inputs report
  "not assessable" instead of passing silently.
- **Hydrochemical interpretation** — Piper (1944) and Gibbs (1970) diagrams,
  Shchukarev classification, and matching against GB/T 14848-2017,
  GB 3838-2002 and GB 5749-2022 standard classes.
- **Optional AI assistance (DeepSeek)** — local computation works fully
  without an API key. With a key, an independent dual-verification re-computes
  CBE and mechanically reconciles the model's per-ion breakdown before any
  result can be adopted.
- **Pluggable extensions** (auto-detected, delete the folder to uninstall):
  - `extensions/academic_charts/` — publication figures (Piper, Gibbs,
    Durov, Schoeller, Stiff) via WQChartPy, in its own environment.
  - `extensions/phreeqc_si/` — saturation indices (calcite, dolomite,
    gypsum, halite) via a bundled PHREEQC 3.8.6 executable.

## Installation

Requirements: **Python 3.14** and the pinned dependency set in
`app/requirements.txt` (Streamlit 1.58.0, pandas 3.0.3, NumPy 2.4.6,
openpyxl 3.1.5, xlrd 2.0.2, requests 2.34.2). The pinned environment matters:
the launcher verifies interpreter and package versions before starting.

```bash
git clone https://github.com/zqiu05651-web/hydrochem-datalab.git
cd hydrochem-datalab
pip install -r app/requirements.txt
python app/launch.py
```

On Windows, `app/安装依赖.bat` installs the dependencies and `app/启动.bat`
starts the workbench. The launcher binds to localhost only and opens the
workbench in your browser. Project data and local settings are stored outside
the application tree (on Windows, under `%LOCALAPPDATA%/HydroChem/`).

First run: choose the built-in simulated project to walk the full workflow.
Simulated values are illustrative and are never presented as measurements.

## Testing

The repository ships with 370+ automated tests covering the computation
kernel, declaration/audit rules, verification gates, and extensions:

```bash
python -m pytest tests app/interface/tests
```

Run them in the pinned environment above; results in other environments may
differ for environment-sensitive UI tests.

## Citation

If you use HydroChem DataLab in research, please cite the software archive:

> See `CITATION.cff`. A Zenodo DOI will be added when the first archived release is made.

## License

MIT — see `LICENSE`.

Third-party components bundled under `extensions/` (WQChartPy, PHREEQC)
remain under their own licenses and are credited in each extension's README.
