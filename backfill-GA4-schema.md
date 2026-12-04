# CLI table schema

The CLI uses `TABLE_PREFIX` as the destination **table name**. It supports the existing schema below. The reporting date is the GA4 property's calendar date.

| Column | BigQuery type | Meaning |
|---|---|---|
| `Event_Name` | `STRING` | GA4 event name or the legacy `ct_active_users` label for session totals |
| `Event_Date` | `DATE` | Report date |
| `Event_Count` | `INT64` | Event count or sessions for traffic rows |
| `Is_Conversion` | `BOOL` | Value derived from `isKeyEvent`, with null for traffic rows |
| `Channel` | `STRING` | GA4 session default channel group |
| `Event_Type` | `STRING` | `Traffic`, `Event`, or `Conversion` |

New tables default to day partitioning on `Event_Date` and clustering on `Event_Name`. Existing tables retain their physical layout. Use a separate table per GA4 property.
