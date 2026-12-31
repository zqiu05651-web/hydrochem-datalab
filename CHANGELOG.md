# Changelog

## 1.5.0

- Carry the adopted pH column's source through SI input, manifest, result CSV, UI and reports. A supplied value alone does not establish measurement. Missing pH still uses the flagged default of 7.
- Reject a result row with inconsistent pH provenance and withhold a mismatched CSV. Keep previous files unchanged. Update the optional SI bridge to 1.1.2.
- Identify the fixed light theme in the sidebar. Use a dedicated default data directory on first launch.

## 1.5 public candidate

- Added a self-contained workbench configuration, backend integrity inventory and separate public QC and minimal export compatibility records.
- Added independent charge-balance and receipt checks to the temporary Streamlit demo and a local verification command.
- Expanded the public suite and added separate native symlink checks. The previous address-only confirmation example is archived. Current controls bind the endpoint, credential source, version and request.
- Documented Windows support and the Linux long-path limitation.


## Earlier preview

- Correction previews now use the export service's content status to identify current packages. Historical packages remain historical.
- Added checks for missing producer approval, changes to dependencies, read-only previews and error propagation.
- Separated pending registration checks from approved identity checks and isolated the cold-start test.
- Added public scientific checks and a Windows file-link check. Documented local installation of PHREEQC.

This source preview has no assigned release tag or DOI.
