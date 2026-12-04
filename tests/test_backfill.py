import importlib.util
import json
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import nbformat
from google.analytics.data_v1beta.types import RunReportResponse

import ga4_backfill as backfill


SCRIPT = Path(__file__).resolve().parents[1] / "backfill-ga4.py"
SPEC = importlib.util.spec_from_file_location("cli", SCRIPT)
CLI = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLI)
START = date(2024, 1, 1)
END = date(2024, 1, 2)


def response(keys, count, metadata=None):
    return RunReportResponse(
        dimension_headers=[{"name": "date"}, {"name": "channel"}],
        metric_headers=[{"name": "sessions"}],
        rows=[
            {"dimension_values": [{"value": "20240101"}, {"value": key}],
             "metric_values": [{"value": "0"}]}
            for key in keys
        ],
        row_count=count,
        metadata=metadata,
    )


class PaginationTests(unittest.TestCase):
    def fetch(self, client):
        return backfill.fetch_report(client, 123, START, END, ("date", "channel"), ("sessions",), 5)

    def test_short_page_uses_actual_offset_and_stable_order(self):
        requests = []
        pages = iter([response(["A", "B"], 3), response(["C"], 3)])

        def read(request, timeout):
            requests.append((request.offset, request.limit, [item.dimension.dimension_name for item in request.order_bys]))
            return next(pages)

        client = Mock()
        client.run_report.side_effect = read
        self.assertEqual(len(self.fetch(client)), 3)
        self.assertEqual(requests, [(0, 5, ["date", "channel"]), (2, 5, ["date", "channel"])])

    def test_empty_report_stops_without_a_duplicate_request(self):
        client = Mock()
        client.run_report.return_value = RunReportResponse()
        self.assertEqual(self.fetch(client), [])
        client.run_report.assert_called_once()

    def test_incomplete_or_repeated_pages_fail(self):
        for second in (response([], 2), response(["A"], 2), response(["B"], 3)):
            with self.subTest(page=second):
                client = Mock()
                client.run_report.side_effect = [response(["A"], 2), second]
                with self.assertRaises(RuntimeError):
                    self.fetch(client)

    def test_quality_metadata_is_reported(self):
        client = Mock()
        client.run_report.return_value = response(["A"], 1, {"subject_to_thresholding": True})
        with self.assertLogs("ga4_backfill", "WARNING") as logged:
            self.fetch(client)
        self.assertIn("subject_to_thresholding", logged.output[0])


class ConversionTests(unittest.TestCase):
    def test_key_event_parsing(self):
        self.assertFalse(backfill.key_event_flag("false"))
        self.assertFalse(backfill.key_event_flag("(not set)"))
        self.assertTrue(backfill.key_event_flag("true"))
        with self.assertRaises(ValueError):
            backfill.key_event_flag("unknown")

    def test_collapsed_flag_values_are_combined_at_destination_grain(self):
        def event(flag, count):
            return {
                "dimension_values": [{"value": value} for value in ("buy", "20240101", flag, "Direct")],
                "metric_values": [{"value": str(count)}],
            }
        rows = RunReportResponse(rows=[event("false", 1), event("(not set)", 2), event("true", 4)]).rows
        with patch.object(backfill, "fetch_report", side_effect=[[], rows]) as fetch:
            actual = backfill.cli_rows(Mock(), {"PROPERTY_ID": "123"}, START, END)
        self.assertIn("isKeyEvent", fetch.call_args.args[4])
        self.assertEqual(actual, [
            ("buy", "20240101", 3, False, "Direct", "Event"),
            ("buy", "20240101", 4, True, "Direct", "Conversion"),
        ])

    def test_cli_date_handling(self):
        self.assertEqual(backfill.resolve_date("2daysAgo", END), date(2023, 12, 31))
        for value in ("2024-02-31", "20240101", "oops"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                backfill.resolve_date(value, END)

    def test_failed_cli_write_has_nonzero_exit(self):
        config = {"INITIAL_FETCH_FROM_DATE": "2024-01-01", "FETCH_TO_DATE": "2024-01-02"}
        with patch.object(CLI, "load_config", return_value=config), \
             patch.object(CLI, "make_clients", return_value=(Mock(), Mock())), \
             patch.object(CLI, "cli_rows"), patch.object(CLI, "write_csv"), \
             patch.object(CLI, "publish_cli", side_effect=RuntimeError("test failure")), \
             self.assertLogs(level="ERROR"):
            self.assertEqual(CLI.main(["--initial_fetch", "--yes"]), 1)


class WriteTests(unittest.TestCase):
    config = {"DATASET_ID": "reports", "TABLE_PREFIX": "_backfill_GA4"}
    rows = [("buy", "20240101", 0, False, "seller's channel", "Event")]

    def setUp(self):
        self.client = Mock(project="test-project")
        self.client.load_table_from_json.return_value.output_rows = 1

    def test_staged_typed_rows_and_atomic_scoped_replacement(self):
        submitted = []

        def load(records, destination, job_config):
            submitted.extend(records)
            self.assertTrue(destination.startswith("test-project.reports._ga4_stage_"))
            self.assertEqual(job_config.write_disposition, "WRITE_EMPTY")
            return SimpleNamespace(result=Mock(), output_rows=1)

        self.client.load_table_from_json.side_effect = load
        backfill.publish_cli(self.client, self.config, self.rows, START, END)
        self.assertEqual(submitted[0]["Event_Date"], "2024-01-01")
        self.assertIs(submitted[0]["Is_Conversion"], False)
        self.assertEqual(submitted[0]["Event_Count"], 0)
        query = self.client.query.call_args.args[0]
        self.assertLess(query.index("BEGIN TRANSACTION"), query.index("DELETE FROM"))
        self.assertIn("BETWEEN @start_date AND @end_date", query)
        self.assertIn("staged.Event_Date = existing.Event_Date", query)
        self.assertLess(query.index("INSERT INTO"), query.index("COMMIT TRANSACTION"))
        self.assertNotIn("seller's channel", query)
        job = self.client.query.call_args.kwargs["job_config"]
        self.assertEqual([param.value for param in job.query_parameters], [START, END])
        self.client.query.return_value.result.assert_called_once()
        self.client.delete_table.assert_called_once()

    def test_stage_failure_or_partial_count_never_mutates_target(self):
        for fail_load in (True, False):
            with self.subTest(fail_load=fail_load):
                client = Mock(project="test-project")
                job = client.load_table_from_json.return_value
                job.output_rows = 0
                if fail_load:
                    job.result.side_effect = RuntimeError("load failed")
                with self.assertRaises(RuntimeError):
                    backfill.publish_cli(client, self.config, self.rows, START, END)
                client.create_table.assert_called_once()
                client.query.assert_not_called()
                client.delete_table.assert_called_once()

    def test_repeated_replace_keeps_one_snapshot_and_other_days(self):
        # Exercise the generated transaction against a local SQL database. BigQuery
        # job submission and parameter binding are mocked as in the other tests.
        with sqlite3.connect(":memory:") as db:
            target = "test-project.reports._backfill_GA4"
            schema = "(Event_Name, Event_Date, Event_Count, Is_Conversion, Channel, Event_Type)"
            db.execute(f"CREATE TABLE `{target}` {schema}")
            db.executemany(f"INSERT INTO `{target}` VALUES (?, ?, ?, ?, ?, ?)", [
                ("buy", "2024-01-01", 20, True, "Direct", "Conversion"),
                ("buy", "2024-01-01", 20, True, "Direct", "Conversion"),
                ("buy", "2024-01-02", 5, True, "Direct", "Conversion"),
                ("ct_active_users", "2024-01-01", 6, None, "Direct", "Traffic"),
            ])

            def load(records, destination, job_config):
                db.execute(f"CREATE TABLE `{destination}` {schema}")
                db.executemany(f"INSERT INTO `{destination}` VALUES (?, ?, ?, ?, ?, ?)",
                               [tuple(row.values()) for row in records])
                db.commit()
                return SimpleNamespace(result=Mock(), output_rows=1)

            def query(sql, job_config):
                for parameter in job_config.query_parameters:
                    sql = sql.replace("@" + parameter.name, "'" + parameter.value.isoformat() + "'")
                return SimpleNamespace(result=lambda: db.executescript(sql))

            self.client.load_table_from_json.side_effect = load
            self.client.query.side_effect = query
            for _ in range(2):
                backfill.publish_cli(self.client, self.config, self.rows, START, END)
            contents = db.execute(f"SELECT Event_Date, Event_Count, Event_Type FROM `{target}`").fetchall()
            self.assertCountEqual(contents, [
                ("2024-01-01", 0, "Event"), ("2024-01-01", 6, "Traffic"),
                ("2024-01-02", 5, "Conversion"),
            ])

    def test_empty_fetch_skips_all_bigquery_calls(self):
        backfill.publish_cli(self.client, self.config, [], START, END)
        self.assertEqual(self.client.mock_calls, [])

    def test_failed_transaction_propagates_and_staging_is_cleaned(self):
        self.client.query.return_value.result.side_effect = RuntimeError("transaction rejected")
        with self.assertRaisesRegex(RuntimeError, "transaction rejected"):
            backfill.publish_cli(self.client, self.config, self.rows, START, END)
        self.client.delete_table.assert_called_once()

    def test_notebook_validates_and_keeps_all_report_variants(self):
        path = SCRIPT.with_name("GA4_tables_backfill.ipynb")
        notebook = nbformat.read(path, as_version=4)
        nbformat.validate(notebook)
        sources = json.loads(path.read_text())["cells"]
        self.assertEqual(sum("notebook_report(" in "".join(cell["source"]) for cell in sources), 14)


if __name__ == "__main__":
    unittest.main()
