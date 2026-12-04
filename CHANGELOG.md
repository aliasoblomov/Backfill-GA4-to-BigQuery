# Changelog

## Unreleased · GA4 aggregate backfill maintenance

- Added standard MIT licensing and recorded the CC0 provenance of the Python ignore template.
- Migrated the Data API to `isKeyEvent` with explicit Boolean parsing and kept the existing CSV and BigQuery column names.
- Made CLI refreshes transactional over staged data and repeated snapshot dates. Load errors propagate with a nonzero exit status.
- Shared authentication and row-count-checked pagination between the CLI and notebook. Moved desktop OAuth to a local callback and JSON token storage.
- Preserved notebook report schemas and isolated the legacy no-date transaction report from the default dated version.
- Added setup and migration guidance, automated mocked regressions, and Python CI.

### Migration and verification

Copy or update your local config and reauthorize once. The existing `--yesterday` and `--initial_fetch` commands still work. Try the new writer in a disposable dataset first. It replaces rows for the affected dates and report families, including previously duplicated or misclassified rows in scope. Use a separate, reviewed repair for other dates. For the notebook, nonempty successful report jobs replace their named tables.

Local verification covered Python syntax, CLI help, notebook structure and mocked report and write regressions. Live GA4 and BigQuery checks require an authorized property and a disposable dataset. The API can return thresholded, sampled, or high-cardinality aggregates and the loader keeps complete report results in memory.
