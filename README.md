# HydroChem 1.5.0

HydroChem is a local Chinese-language Streamlit workbench for water chemistry. It records column provenance, reporting basis, charge balance (CBE), quality decisions, figures and traceable exports. Use a fresh project. The core works without API credentials, online inference, WQChartPy or PHREEQC.

The desktop uses a fixed light theme. Use the symlink check on a Windows host with native link creation privileges. The optional PHREEQC bridge reports the origin of each supplied pH and identifies missing pH separately. See [SI provenance](extensions/phreeqc_si/README.md).

## Start on Windows

Extract to a short writable folder. In PowerShell, open the folder containing this README and run the following commands with 64-bit Python 3.14 installed. Only package installation needs internet access. Use a clean environment.

~~~powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app/requirements-stage4-bulk.lock.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -B app/launch.py --check
.\.venv\Scripts\python.exe -B app/launch.py
~~~

For subsequent starts use the last command. The launcher serves the UI on 127.0.0.1 and prints the URL and storage folder. Keep the console open. Stop with Ctrl+C. Data defaults to the current user's local application data under HydroChem/public_1_5_0. To use another location set HYDROCHEM_DATA_HOME to a short, new, writable folder outside the checkout before launching. Avoid opening original research projects during evaluation.

## Reproduce the synthetic workflow

1. Choose **新建模拟体验项目**. This creates a project and a synthetic two-row Excel workbook. Select **读取工作表并预览**, **预览字段映射**, review the range and fields and confirm them.
2. Select mg/L for ions and TDS, dimensionless pH, µS/cm for EC and °C for temperature. Choose ion reporting bases for HCO3 and NO3. Declare **模拟 / 测试数据（非实测）**, name the software as provider, describe the demo purpose and confirm the input columns.
3. Save the declarations, prepare input and explicitly authorize **计算并保存 CBE**. Check DEMO-A1 and DEMO-A2 and their synthetic labels. Examine the Piper, Gibbs and CBE plots. Run the raw QC check and generate diagnostic clues.
4. Check disclosure scope and authorize only your synthetic batch. Remove unauthorized excluded rows from a separate clean source before import. Keep the original intact. Generate and save the results, keep the independent receipt and use **核验并准备下载**. Reopen the project and compare the batch and the audit events.
5. For an independent file check run the command below with the actual package, receipt and expected SHA-256. An optional --full-audit argument takes an AuditStore full-chain JSON export. Keep that file local. A filtered excerpt cannot establish full-chain membership.

~~~powershell
.\.venv\Scripts\python.exe -B verify_export.py results.zip receipt.json --sha256 HEX_DIGEST
~~~

## Reproduce the public checks

From the same folder run all three commands. CI runs the same checks on Windows and Linux. Native symlink creation is mandatory for the file-link test. A privilege error fails that check. The archived address-only contract remains available via pytest -m legacy_contract. Current controls require confirmation of both credential source and version.

~~~powershell
.\.venv\Scripts\python.exe -B ci/units.py general
.\.venv\Scripts\python.exe -B ci/units.py symlink
.\.venv\Scripts\python.exe -B ci/smoke.py
~~~

The smoke test launches Streamlit, checks loopback health, then drives the application using Streamlit AppTest in temporary storage with no extension folder. It checks independent decimal arithmetic, both QC objects, rendered SVG output, export, receipt mismatch rejection, the supplied full chain and project reopening. A separate nitrate benchmark compares 14.0067 mg/L as N with 62.004 mg/L as nitrate. The reference value for each is 1 meq/L.

## Optional PHREEQC

Download the PHREEQC batch program from [USGS](https://water.usgs.gov/water-resources/software/PHREEQC/index.html) separately. The bridge targets the Windows 64-bit batch executable and matching database from 3.8.6-17100. Review their distribution terms. For local use put the executable at `extensions/phreeqc_si/bin/phreeqc.exe` and the matching file at `extensions/phreeqc_si/database/phreeqc.dat`. Refresh the SI page. Both folders are ignored by Git. No binaries or thermodynamic databases are supplied. The synthetic workbench check does not run SI.

See [known limits](KNOWN_LIMITS.md) and [contribution guidance](CONTRIBUTING.md). Cite Zhi Qiu and the exact revision using CITATION.cff. Released under the MIT license.
