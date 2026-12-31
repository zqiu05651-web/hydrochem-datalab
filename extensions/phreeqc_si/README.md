# PHREEQC SI bridge

See the [workbench setup](../../README.md) for the optional batch program and database. Neither is distributed here. The core workflow and its tests require neither. Record the executable version, database hash, analytical basis and assumptions before interpreting saturation indices.

## 1.1.2 pH provenance

The workbench exports a pH_source code with each input row. The code describes the adopted pH column. A global simulation label for some other field is insufficient to classify the pH. Blank pH uses assumed_default (pH 7) with a warning. Missing or legacy source metadata on a supplied pH gives unverified. The console program transports origin declarations, it cannot authenticate external CSV claims. The workbench checks returned rows against its own input and compares CSV labels to the manifest.

Use the matching script and extension metadata together. The numerical conversion rules and thermodynamic database are unchanged. Do not overwrite older reports. To reproduce an earlier calculation retain the original program, database, input and settings.
