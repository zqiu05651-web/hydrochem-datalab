# Known limits for HydroChem 1.5.0

- The application uses a light theme. Switching themes is unavailable in this release.
- For SI results, keep the 1.1.2 bridge with this UI. Older bridge results labelled every provided pH as measured. Treat those labels as unverified. Keep earlier outputs intact and rerun in a new project with documented input sources if provenance matters.

- Windows x64 with Python 3.14 is the supported platform for 1.5.0. Linux runs the public suite for compatibility monitoring. B1 concerns the preflight check for extremely long project paths on Linux. A fix is planned for v1.6. Use short writable project and export paths. The public suite does not certify B1.
- Native Windows symbolic-link creation requires sufficient privileges. A WinError 1314 prevents that test from establishing a result. The CI check fails in this case.
- Work with new projects. Historical project compatibility and migration have not been validated with real projects. Keep older projects, software and original inputs separate.
- Keep the supplied dependency lock. Streamlit 1.58 emits deprecation notices for embedded HTML charts. Recheck chart rendering before upgrading Streamlit.
- The QC and minimal export compatibility records cover the exact public runtime combination. The legacy QC field at the top of the export registration is historical. The live QC implementation and the accepted combination control verification. Replacing code, reformatting files or changing line endings can invalidate identities. Do not regenerate identities to bypass checks.
- Charge balance is an ionic consistency check. It cannot establish drinking-water safety, sample origin or scientific correctness. Confirm the reporting basis explicitly, especially nitrate and alkalinity. Unresolved inputs may block calculations.
- A receipt alone cannot prove membership in a separately held full audit chain. Preserve original evidence and compare digests with independently retained values. Authorization to export a batch does not imply permission to share every row in an uploaded source.
- The supplied SI bridge needs separately installed PHREEQC and a database. No external SI engine or optional academic plotting extension is validated by the core smoke test. Optional AI assistance requires separate setup. Never submit sensitive data to external services.
