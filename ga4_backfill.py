"""Shared GA4 Data API authentication, pagination and BigQuery writes."""

import csv
import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zoneinfo import ZoneInfo

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import DateRange, Dimension, Metric, OrderBy, RunReportRequest
from google.cloud import bigquery
from google.oauth2.credentials import Credentials
from google.oauth2.service_account import Credentials as ServiceCredentials
from google_auth_oauthlib.flow import InstalledAppFlow


LOGGER = logging.getLogger(__name__)
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
BIGQUERY_SCOPE = "https://www.googleapis.com/auth/bigquery"
CLI_SCHEMA = (
    ("Event_Name", "STRING"),
    ("Event_Date", "DATE"),
    ("Event_Count", "INTEGER"),
    ("Is_Conversion", "BOOLEAN"),
    ("Channel", "STRING"),
    ("Event_Type", "STRING"),
)
CSV_HEADER = ("Event Name", "Event Date", "Event Count", "Is Conversion", "Channel", "Event_Type")


def load_config(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def reporting_today(config):
    if config.get("PROPERTY_TIME_ZONE"):
        return datetime.now(ZoneInfo(config["PROPERTY_TIME_ZONE"])).date()
    return date.today()


def resolve_date(value, today):
    if value == "today":
        return today
    if value == "yesterday":
        return today - timedelta(days=1)
    if isinstance(value, str) and re.fullmatch(r"[0-9]+daysAgo", value):
        return today - timedelta(days=int(value[:-7]))
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"Expected a YYYY-MM-DD or GA4 relative date, received {value!r}")
    return date.fromisoformat(value)


def configured_range(config):
    today = reporting_today(config)
    start = resolve_date(config["INITIAL_FETCH_FROM_DATE"], today)
    end = resolve_date(config.get("FETCH_TO_DATE") or "today", today)
    if start > end:
        raise ValueError("INITIAL_FETCH_FROM_DATE must be on or before FETCH_TO_DATE")
    return start, end


def make_clients(config):
    property_id = str(config["PROPERTY_ID"])
    if not re.fullmatch(r"[0-9]+", property_id):
        raise ValueError("PROPERTY_ID must be the numeric GA4 property ID")
    validate_identifier(config["DATASET_ID"], "DATASET_ID")
    scopes = config.get("SCOPES") or [ANALYTICS_SCOPE]

    if config.get("ANALYTICS_SERVICE_ACCOUNT_FILE"):
        analytics_credentials = ServiceCredentials.from_service_account_file(
            config["ANALYTICS_SERVICE_ACCOUNT_FILE"], scopes=scopes
        )
    else:
        token_path = Path("token.json")
        if token_path.exists():
            analytics_credentials = Credentials.from_authorized_user_file(token_path, scopes)
        else:
            flow = InstalledAppFlow.from_client_secrets_file(config["CLIENT_SECRET_FILE"], scopes)
            analytics_credentials = flow.run_local_server(host="localhost", port=0)
            descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(analytics_credentials.to_json())

    if config.get("SERVICE_ACCOUNT_FILE"):
        bq_credentials = ServiceCredentials.from_service_account_file(
            config["SERVICE_ACCOUNT_FILE"], scopes=[BIGQUERY_SCOPE]
        )
        bq_client = bigquery.Client(
            credentials=bq_credentials, project=config.get("BQ_PROJECT_ID") or bq_credentials.project_id
        )
    else:
        bq_client = bigquery.Client(project=config.get("BQ_PROJECT_ID"))

    return BetaAnalyticsDataClient(credentials=analytics_credentials), bq_client


def fetch_report(client, property_id, start, end, dimensions, metrics, page_size=10000):
    """Fetch a complete report in dimension order, or raise before any write."""
    if not 1 <= page_size <= 250000:
        raise ValueError("page_size must be between 1 and 250000")
    request = RunReportRequest(
        property=f"properties/{property_id}",
        date_ranges=[DateRange(start_date=start.isoformat(), end_date=end.isoformat())],
        dimensions=[Dimension(name=name) for name in dimensions],
        metrics=[Metric(name=name) for name in metrics],
        order_bys=[OrderBy(dimension=OrderBy.DimensionOrderBy(dimension_name=name)) for name in dimensions],
        limit=page_size,
    )
    rows = []
    keys = set()
    expected = None
    while True:
        request.offset = len(rows)
        page = client.run_report(request, timeout=60)
        if expected is None:
            expected = page.row_count
        if page.row_count != expected or (not page.rows and len(rows) < expected):
            raise RuntimeError("GA4 pagination did not return a stable, complete report")
        metadata = page.metadata
        if getattr(metadata, "data_truncation_reasons", ()):
            raise RuntimeError("GA4 reported data truncation. Try a narrower reporting period.")
        if request.offset == 0:
            for field in ("subject_to_thresholding", "data_loss_from_other_row", "sampling_metadatas"):
                if getattr(metadata, field, None):
                    LOGGER.warning("GA4 report %s: %s", "/".join(dimensions), field)
        if page.rows:
            if [header.name for header in page.dimension_headers] != list(dimensions):
                raise RuntimeError("Unexpected GA4 dimension headers")
            if [header.name for header in page.metric_headers] != list(metrics):
                raise RuntimeError("Unexpected GA4 metric headers")
        for row in page.rows:
            key = tuple(value.value for value in row.dimension_values)
            if len(key) != len(dimensions) or len(row.metric_values) != len(metrics) or key in keys:
                raise RuntimeError("GA4 returned malformed rows or repeated dimension keys")
            keys.add(key)
            rows.append(row)
        if len(rows) > expected:
            raise RuntimeError("GA4 returned more rows than its advertised rowCount")
        if len(rows) == expected:
            return rows


def event_date(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError(f"Invalid GA4 date {value!r}")
    return datetime.strptime(value, "%Y%m%d").date()


def key_event_flag(value):
    if value.lower() in {"true", "1"}:
        return True
    if value.lower() in {"false", "0", "", "(not set)"}:
        return False
    raise ValueError(f"Unexpected isKeyEvent value {value!r}")


def cli_rows(client, config, start, end):
    property_id = config["PROPERTY_ID"]
    sessions = fetch_report(
        client, property_id, start, end, ("date", "sessionDefaultChannelGroup"), ("sessions",)
    )
    events = fetch_report(
        client, property_id, start, end,
        ("eventName", "date", "isKeyEvent", "sessionDefaultChannelGroup"), ("eventCount",)
    )
    rows = []
    for row in sessions:
        day, channel = (value.value for value in row.dimension_values)
        rows.append(("ct_active_users", day, int(row.metric_values[0].value), None, channel, "Traffic"))
    event_counts = {}
    for row in events:
        name, day, key_event, channel = (value.value for value in row.dimension_values)
        # GA4 can report both false and unset. They share the legacy Boolean grain.
        key = (name, day, key_event_flag(key_event), channel)
        event_counts[key] = event_counts.get(key, 0) + int(row.metric_values[0].value)
    for (name, day, is_key_event, channel), count in sorted(
        event_counts.items(), key=lambda item: item[0][1]
    ):
        rows.append((name, day, count, is_key_event, channel,
                     "Conversion" if is_key_event else "Event"))
    for _, day, _, _, _, _ in rows:
        if not start <= event_date(day) <= end:
            raise ValueError(f"GA4 returned a date outside the requested range: {day}")
    return rows


def validate_identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError(f"{label} must contain only letters, digits, underscores or hyphens")
    return value


def table_id(client, config, name):
    return ".".join((
        validate_identifier(client.project, "BigQuery project"),
        validate_identifier(config["DATASET_ID"], "DATASET_ID"),
        validate_identifier(name, "table name"),
    ))


def write_csv(path, header, rows):
    """Publish a complete CSV, even if a concurrent reader has it open."""
    path = Path(path)
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as file:
        temp_path = file.name
        try:
            writer = csv.writer(file)
            writer.writerow(header)
            writer.writerows(rows)
            file.close()
            os.replace(temp_path, path)
        finally:
            Path(temp_path).unlink(missing_ok=True)


def publish_cli(client, config, rows, start, end):
    if not rows:
        return
    target_name = config["TABLE_PREFIX"]
    target_id = table_id(client, config, target_name)
    stage_id = table_id(client, config, f"_ga4_stage_{uuid4().hex}")
    schema = [bigquery.SchemaField(*field) for field in CLI_SCHEMA]
    columns = ", ".join(name for name, _ in CLI_SCHEMA)

    target = bigquery.Table(target_id, schema=schema)
    if config.get("PARTITION_BY", "Event_Date"):
        target.time_partitioning = bigquery.TimePartitioning(field=config.get("PARTITION_BY", "Event_Date"))
    if config.get("CLUSTER_BY", "Event_Name"):
        target.clustering_fields = [config.get("CLUSTER_BY", "Event_Name")]

    stage = bigquery.Table(stage_id, schema=schema)
    stage.expires = datetime.now(timezone.utc) + timedelta(days=1)
    client.create_table(stage)
    try:
        records = (
            dict(zip((name for name, _ in CLI_SCHEMA), (row[0], event_date(row[1]).isoformat(), *row[2:])))
            for row in rows
        )
        load_job = client.load_table_from_json(
            records, stage_id, job_config=bigquery.LoadJobConfig(
                schema=schema, write_disposition=bigquery.WriteDisposition.WRITE_EMPTY
            )
        )
        load_job.result()
        if load_job.output_rows != len(rows):
            raise RuntimeError("BigQuery staging row count did not match the fetched rows")

        client.create_table(target, exists_ok=True)
        client.query(
            f"""BEGIN TRANSACTION;
DELETE FROM `{target_id}` AS existing
WHERE existing.Event_Date BETWEEN @start_date AND @end_date
  AND existing.Event_Type IN ('Traffic', 'Event', 'Conversion')
  AND EXISTS (
    SELECT 1 FROM `{stage_id}` AS staged
    WHERE staged.Event_Date = existing.Event_Date
      AND (staged.Event_Type = 'Traffic') = (existing.Event_Type = 'Traffic')
  );
INSERT INTO `{target_id}` ({columns})
SELECT {columns} FROM `{stage_id}`;
COMMIT TRANSACTION;""",
            job_config=bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("start_date", "DATE", start),
                bigquery.ScalarQueryParameter("end_date", "DATE", end),
            ]),
        ).result()
    finally:
        try:
            client.delete_table(stage, not_found_ok=True)
        except Exception as error:
            LOGGER.warning("Could not remove staging table %s (expires automatically): %s", stage_id, error)


def notebook_report(analytics, client, config, definition):
    """Run one of the original notebook reports, retaining its schema and CSV filename."""
    from math import isfinite

    name, dimensions, metrics, fields, partition = definition
    start, end = configured_range(config)
    destination = table_id(client, config, name)
    response = fetch_report(analytics, config["PROPERTY_ID"], start, end, dimensions, metrics)
    schema = [bigquery.SchemaField(*field) for field in fields]
    rows = []
    for row in response:
        values = [value.value for value in (*row.dimension_values, *row.metric_values)]
        record = {}
        for (column, field_type), value in zip(fields, values):
            if column == "date":
                day = event_date(value)
                if not start <= day <= end:
                    raise ValueError(f"GA4 returned a date outside the requested range: {day}")
                value = day.isoformat() if field_type == "DATE" else value
            elif field_type == "INTEGER":
                value = int(value)
            elif field_type == "FLOAT":
                value = float(value)
                if not isfinite(value):
                    raise ValueError(f"{column} is not finite")
            record[column] = value
        rows.append(record)

    header = [field[0] for field in fields]
    write_csv(f"{name}.csv", header, (row.values() for row in rows))
    if not rows:
        LOGGER.warning("%s returned no rows. Existing BigQuery contents were preserved.", name)
        return
    options = bigquery.LoadJobConfig(schema=schema, write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    if partition:
        options.time_partitioning = bigquery.TimePartitioning(field=partition)
    client.load_table_from_json(rows, destination, job_config=options).result()
    print(f"Loaded {len(rows):,} rows to {destination}")
