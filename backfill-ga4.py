"""Command line entry point for loading historical aggregate GA4 reports."""

import argparse
import logging
import os
from datetime import timedelta

from ga4_backfill import (
    CSV_HEADER,
    cli_rows,
    configured_range,
    load_config,
    make_clients,
    publish_cli,
    reporting_today,
    write_csv,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--yesterday", action="store_true", help="Fetch yesterday in the reporting timezone.")
    modes.add_argument("--initial_fetch", action="store_true", help="Fetch the configured date range.")
    parser.add_argument("--config", default=os.environ.get("GA4_BACKFILL_CONFIG", "config.json"))
    parser.add_argument("--yes", action="store_true", help="Confirm an initial fetch without prompting.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        config = load_config(args.config)
        if args.yesterday:
            start = end = reporting_today(config) - timedelta(days=1)
        else:
            start, end = configured_range(config)
            if not args.yes and input(f"Refresh {start} through {end} inclusive? (yes/no): ").strip().lower() != "yes":
                print("Backfill cancelled.")
                return 0
        print(f"Fetching {start} through {end} inclusive.", flush=True)
        analytics, warehouse = make_clients(config)
        rows = cli_rows(analytics, config, start, end)
        write_csv("output.csv", CSV_HEADER, rows)
        publish_cli(warehouse, config, rows, start, end)
        print(f"Published {len(rows):,} rows. CSV: output.csv")
    except Exception as error:
        logging.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
