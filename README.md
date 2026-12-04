# Backfill GA4 reports to BigQuery

Use the Python CLI or notebook to save historical **aggregate reports** from the Google Analytics Data API. The CLI writes daily counts by channel and event. The notebook offers additional traffic, ecommerce, device, advertising, and page reports.

## Get started

1. Enable the Google Analytics Data API and BigQuery API. Create a BigQuery dataset dedicated to reporting. Give the BigQuery identity BigQuery Job User on the job project and BigQuery Data Editor on the destination dataset. Give the Analytics identity read access to the GA4 property.
2. Install Python 3.10 or later and run these commands from the repository directory.

   ```sh
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   cp config.json config.local.json
   ```

3. Set the numeric `PROPERTY_ID`, `DATASET_ID`, `INITIAL_FETCH_FROM_DATE`, and `FETCH_TO_DATE` in `config.local.json`. Set `PROPERTY_TIME_ZONE` to the property's IANA timezone, for example `Europe/Rome`. Omit it to use the machine's local date.
4. Configure Analytics and BigQuery credentials.

   | Service | Configuration |
   |---|---|
   | GA4 on a local desktop | Create a **Desktop app** OAuth client and set `CLIENT_SECRET_FILE` to its downloaded JSON file. The first run opens a browser and writes an authorized-user `token.json` in the working directory. |
   | GA4 on a server or in Colab | Set `ANALYTICS_SERVICE_ACCOUNT_FILE` to a service account JSON file for an account granted access to the GA4 property. |
   | BigQuery | Set `SERVICE_ACCOUNT_FILE` to a BigQuery service account JSON file. To use Application Default Credentials, leave that field empty and configure ADC. Set optional `BQ_PROJECT_ID` to override the credential's project. |

   Store credential files outside the repository or under the ignored `credentials/` directory. Keep `token.json` private. Existing `token.pickle` files can be removed after the first successful reauthorization.

   See Google's [Data API quickstart](https://developers.google.com/analytics/devguides/reporting/data/v1/quickstart), [desktop OAuth setup](https://developers.google.com/identity/protocols/oauth2/native-app), and [BigQuery IAM roles](https://docs.cloud.google.com/bigquery/docs/access-control).

## Run the CLI

```sh
python backfill-ga4.py --config config.local.json --yesterday
python backfill-ga4.py --config config.local.json --initial_fetch
```

For unattended initial runs, add `--yes`. The start and end dates are inclusive. `FETCH_TO_DATE` accepts `YYYY-MM-DD`, `today`, `yesterday`, or a relative value such as `2daysAgo`. Test with a short range in a new dataset before scheduling.

The CLI writes `output.csv` and the configured destination table (default `_backfill_GA4`). Its existing columns and types are listed in the [CLI schema](backfill-GA4-schema.md). A rerun refreshes only the reporting dates and report families returned by GA4. A complete staged load is required before replacing those rows in a single transaction. Dates without results and rows outside the CLI's report families are preserved. Configure one GA4 property per destination table. Serialize scheduled runs against the same table, as BigQuery can cancel conflicting transactions.

The legacy `ct_active_users` row contains **sessions**. `Is_Conversion` is the legacy column name for GA4's `isKeyEvent`; `Event_Type` still uses `Traffic`, `Event`, and `Conversion`. Old rows outside the refreshed dates—including duplicates and incorrectly classified flags—need a separate repair or an explicitly scoped rerun. Recent legacy streaming rows may need time to leave BigQuery's streaming buffer before they can be updated.

## Run the notebook

Open [GA4_tables_backfill.ipynb](GA4_tables_backfill.ipynb) from a local checkout, or clone the repository and switch to its directory in Colab. Install dependencies, run the setup cell, then execute the report cells you need. Each cell writes a CSV and replaces its named BigQuery report table only after successfully loading a nonempty result. Choose the dated transaction-item report for new tables. An optional cell retains the older no-date transaction schema for projects that depend on it.

## Known limitations

These tables preserve the report's aggregation grain. They cannot reconstruct historical native `events_YYYYMMDD` exports or recover nested event parameters and user-level event sequences. Distinct users, rates, and per-user metrics need the right denominators or a fresh report at the desired grain. Report availability and exact values depend on property configuration, retention, thresholding, sampling, cardinality, and attribution. An empty result preserves the existing table, so review it before interpreting missing days as zeros. Large or frequently refreshed reports can consume significant GA4 quota and memory.

## Related tools

- [Bigquery-GA4-Queries](https://github.com/aliasoblomov/Bigquery-GA4-Queries) provides GoogleSQL for raw GA4 exports.
- [N8N-GA4-Backfill-Workflow](https://github.com/aliasoblomov/N8N-GA4-Backfill-Workflow) is the companion visual loader for aggregate reports.
- Google provides a managed [GA4 transfer for supported aggregate reports](https://docs.cloud.google.com/bigquery/docs/google-analytics-4-transfer) and a separate [raw BigQuery export](https://support.google.com/analytics/answer/7029846?hl=en).

## Community Adoption

The two companion projects have independently documented references. BigFunctions credits the SQL repository as the source for its GA4 table functions. Himanshu Sharma covers the n8n workflow in a public walkthrough. [BigFunctions documentation](https://unytics.io/bigfunctions/bigfunctions/create_ga4_views/) · [n8n walkthrough](https://www.linkedin.com/pulse/how-use-n8n-backfill-ga4-data-bigquery-himanshu-sharma-9dxke)

See [contributing](CONTRIBUTING.md), the [changelog](CHANGELOG.md), and the [MIT license](LICENSE).
