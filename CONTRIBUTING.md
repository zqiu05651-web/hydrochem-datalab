# Contributing to HydroChem DataLab

Thank you for your interest. HydroChem DataLab is maintained by a small
research team, so please keep reports focused and reproducible.

## Reporting bugs

Open an issue with:

1. What you did (workflow step: import / verify / CBE / QC / export /
   extension), and what you expected to happen.
2. What actually happened, including the exact on-screen message.
3. Your environment: operating system, Python version, and confirmation that
   the pinned dependencies in `app/requirements.txt` were used.
4. A **synthetic** example file that reproduces the problem, if a file is
   involved. Never attach real sampling data you do not have the right to
   share — HydroChem projects can contain sensitive location and laboratory
   information.

## Suggesting features

Open an issue describing the hydrochemical task, not just the UI change.
Features that affect computed results must state how correctness will be
verified (hand calculation, reference software, or published example).

## Code contributions

- The computation backend (`app/hydrochem_datalab/`) follows a strict
  change discipline: behaviour changes require contract tests, and the
  delivery manifest hashes must be regenerated. Expect discussion before
  large backend changes are accepted.
- Frontend and extension changes are easier to accept; new extensions should
  follow the existing auto-detected folder pattern under `extensions/` and
  must degrade honestly (show "not ready", never fake results) when their
  runtime is missing.
- Run the test suite in the pinned environment before submitting:

  ```bash
  python -m pytest tests app/interface/tests
  ```

- By contributing, you agree that your contribution is licensed under the
  project's MIT license.

## Conduct

Be respectful and constructive. This project follows the spirit of the
Contributor Covenant; harassment or bad-faith participation will result in
removal from the discussion spaces.
