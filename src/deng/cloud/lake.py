"""The data lake: one Cloud Storage bucket, one object per answer.

Layout - Hive-style, so BigQuery and a person read the day off the path:

    raw/<table>/ingestion_date=<YYYY-MM-DD>/<key>.json   one API answer
    raw/team_crest_images/<url hash>                     one crest image, as received

`<table>` is the raw table the answer belongs to (football_data, open_meteo,
osm_venues, odds_api, team_crests) and `<key>` names the question: the
endpoint and its parameters, the venue, the club, the odds request and fetch
time. Each object holds one line of JSON - an *envelope* with the provenance
(source, endpoint, parameters, URL, run, receipt time, hash) and the payload
exactly as the API sent it - which BigQuery loads as one row.

The central property, the same as the local raw zone's: **the object name is
deterministic per question and day.** Asking the same question again on the
same day overwrites the object instead of adding a second one, so a rerun cannot
inflate the lake (bucket versioning keeps the overwritten answer for 30 days -
terraform/main.tf). A new day is a new object, so the history is kept.

Only odds are keyed by their fetch time as well: their intraday history is the
data (ADR-005), exactly like the append-only raw.odds_api locally.

Storage goes through the small `ObjectStore` interface: Cloud Storage in
production (`GcsObjectStore`), a dictionary in the unit tests
(`MemoryObjectStore`). The production path is source -> memory -> bucket;
nothing is written to a local disk on the way.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Protocol

from deng.database.raw_loader import count_records, hash_payload

RAW_PREFIX = "raw"
CREST_IMAGE_TABLE = "team_crest_images"

# The raw tables of the warehouse, in load order. Each has a folder in the lake
# and a table in the <prefix>_raw dataset (sql/bigquery/schema/010_raw_tables.sql).
RAW_TABLES: tuple[str, ...] = (
    "football_data",
    "osm_venues",
    "team_crests",
    "open_meteo",
    "odds_api",
)

# The fields of each table's envelope. tests/test_cloud_lake.py checks them
# against the BigQuery DDL, so writer and table cannot drift apart unnoticed.
ENVELOPE_FIELDS: dict[str, tuple[str, ...]] = {
    "football_data": (
        "source",
        "endpoint",
        "request_params",
        "request_url",
        "ingestion_date",
        "ingested_at",
        "run_id",
        "payload_hash",
        "record_count",
        "payload",
    ),
    "open_meteo": (
        "source",
        "endpoint",
        "venue_team_id",
        "request_params",
        "request_url",
        "ingestion_date",
        "ingested_at",
        "run_id",
        "payload_hash",
        "payload",
    ),
    "osm_venues": (
        "source",
        "endpoint",
        "team_id",
        "request_params",
        "request_url",
        "ingestion_date",
        "ingested_at",
        "run_id",
        "payload_hash",
        "review_status",
        "review_note",
        "timezone",
        "payload",
    ),
    "odds_api": (
        "source",
        "endpoint",
        "request_key",
        "fetch_key",
        "request_params",
        "request_url",
        "ingestion_date",
        "ingested_at",
        "run_id",
        "payload_hash",
        "event_count",
        "requests_remaining",
        "requests_used",
        "requests_last",
        "payload",
    ),
    "team_crests": (
        "crest_url",
        "team_id",
        "content_type",
        "image_sha256",
        "byte_size",
        "image_object",
        "ingestion_date",
        "fetched_at",
        "run_id",
    ),
}

OBJECT_NAME = re.compile(
    r"raw/(?P<table>[a-z_]+)/ingestion_date=(?P<day>\d{4}-\d{2}-\d{2})/(?P<key>[^/]+)\.json"
)
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~=-]{0,250}")
ENDPOINT_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")
PARAM_PART = re.compile(r"[A-Za-z0-9_.:-]+")


class ObjectStore(Protocol):
    """The four operations the lake needs from a bucket."""

    def write(self, name: str, data: bytes, content_type: str, metadata: Mapping[str, str]) -> None:
        """Create or overwrite one object."""

    def read(self, name: str) -> bytes:
        """The bytes of one object."""

    def metadata(self, name: str) -> dict[str, str] | None:
        """The custom metadata of one object, None if it does not exist."""

    def list(self, prefix: str) -> list[str]:
        """The names of every object under a prefix."""


# A request that stalls is cut short and retried instead of waiting it out. The
# library's defaults (60 s without data, then give up retrying after 120 s) let
# two stalls fail a whole step; in Google Cloud Shell single requests to Cloud
# Storage stall for minutes at random (docs/cloud-runbook.md, Troubleshooting).
# 15 s without a byte is a stall for objects of at most a few hundred KB; every
# retry opens a new connection (deng.cloud.clients.without_connection_reuse).
REQUEST_TIMEOUT = (10.0, 15.0)  # seconds: connect, read (between two chunks of data)
RETRY_BUDGET_SECONDS = 600.0  # all attempts of one request together


def _retry() -> Any:
    """The library's retry policy (transient errors only), with a longer budget."""
    from google.cloud.storage.retry import DEFAULT_RETRY  # the cloud extra is optional

    return DEFAULT_RETRY.with_timeout(RETRY_BUDGET_SECONDS)


class GcsObjectStore:
    """`ObjectStore` on a Cloud Storage bucket (or fake-gcs-server).

    Every request runs with `REQUEST_TIMEOUT` and `_retry()`. Retrying an upload
    is safe: object names are deterministic, so a repeated write replaces the
    object with the same bytes.
    """

    def __init__(self, client: Any, bucket_name: str) -> None:
        """Bind to one bucket.

        The bucket itself is never fetched: the pipeline's role
        (roles/storage.objectUser) covers objects, not bucket metadata.
        """
        self._client = client
        self._bucket = client.bucket(bucket_name)
        self.bucket_name = bucket_name

    def write(self, name: str, data: bytes, content_type: str, metadata: Mapping[str, str]) -> None:
        """Upload in one request; a failed upload leaves no partial object."""
        blob = self._bucket.blob(name)
        blob.metadata = dict(metadata)
        blob.upload_from_string(
            data, content_type=content_type, timeout=REQUEST_TIMEOUT, retry=_retry()
        )

    def read(self, name: str) -> bytes:
        """Download one object."""
        return self._bucket.blob(name).download_as_bytes(timeout=REQUEST_TIMEOUT, retry=_retry())

    def metadata(self, name: str) -> dict[str, str] | None:
        """One metadata request; the payload is not downloaded."""
        blob = self._bucket.get_blob(name, timeout=REQUEST_TIMEOUT, retry=_retry())
        return None if blob is None else dict(blob.metadata or {})

    def list(self, prefix: str) -> list[str]:
        """Names only - listing never downloads an object."""
        blobs = self._client.list_blobs(
            self._bucket, prefix=prefix, timeout=REQUEST_TIMEOUT, retry=_retry()
        )
        return [blob.name for blob in blobs]


class MemoryObjectStore:
    """`ObjectStore` in a dictionary - for unit tests, never for a real run."""

    def __init__(self) -> None:
        """Start empty."""
        self.objects: dict[str, tuple[bytes, str, dict[str, str]]] = {}

    def write(self, name: str, data: bytes, content_type: str, metadata: Mapping[str, str]) -> None:
        """Store or replace."""
        self.objects[name] = (data, content_type, dict(metadata))

    def read(self, name: str) -> bytes:
        """Raises KeyError like a missing object."""
        return self.objects[name][0]

    def metadata(self, name: str) -> dict[str, str] | None:
        """None for a missing object."""
        found = self.objects.get(name)
        return None if found is None else dict(found[2])

    def list(self, prefix: str) -> list[str]:
        """Sorted, like Cloud Storage lists."""
        return sorted(name for name in self.objects if name.startswith(prefix))


@dataclass(frozen=True)
class LakeObject:
    """One answer in the lake, identified by its name alone."""

    name: str
    table: str
    ingestion_date: date
    key: str


@dataclass(frozen=True)
class PutResult:
    """What writing one answer did: a new question, a changed answer, or the same again."""

    name: str
    action: str  # INSERTED | UPDATED | UNCHANGED
    payload_hash: str


def object_name(table: str, ingestion_date: date, key: str) -> str:
    """raw/<table>/ingestion_date=<day>/<key>.json - validated, so it can be parsed back."""
    if table not in ENVELOPE_FIELDS:
        raise ValueError(f"unknown raw table {table!r}")
    if not KEY.fullmatch(key):
        raise ValueError(f"object key {key!r} contains characters a lake key may not use")
    return f"{RAW_PREFIX}/{table}/ingestion_date={ingestion_date.isoformat()}/{key}.json"


def parse_object_name(name: str) -> LakeObject | None:
    """The table, day and key of an answer's object name; None for anything else."""
    found = OBJECT_NAME.fullmatch(name)
    if found is None:
        return None
    return LakeObject(
        name=name,
        table=found["table"],
        ingestion_date=date.fromisoformat(found["day"]),
        key=found["key"],
    )


def football_key(endpoint: str, params: Mapping[str, Any]) -> str:
    """`competitions/CL/matches` + {season: 2023} -> `competitions.CL.matches~season=2023`.

    Reversible (football_endpoint), so the planning reads can tell a current
    season's answer from a past season's by the name alone.
    """
    segments = endpoint.strip("/").split("/")
    if not all(ENDPOINT_SEGMENT.fullmatch(s) for s in segments):
        raise ValueError(f"endpoint {endpoint!r} cannot be used in an object name")
    parts = [".".join(segments)]
    for name, value in sorted(params.items()):
        if not (PARAM_PART.fullmatch(str(name)) and PARAM_PART.fullmatch(str(value))):
            raise ValueError(f"parameter {name}={value!r} cannot be used in an object name")
        parts.append(f"{name}={value}")
    return "~".join(parts)


def football_endpoint(key: str) -> tuple[str, dict[str, str]]:
    """The inverse of football_key: (endpoint, parameters)."""
    first, *params = key.split("~")
    return first.replace(".", "/"), dict(part.split("=", 1) for part in params)


def url_hash(url: str) -> str:
    """A stable, name-safe key for a URL (crests are keyed by their URL)."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


def params_hash(params: Mapping[str, Any]) -> str:
    """A short, stable key for a set of request parameters."""
    return hash_payload(dict(params))[:12]


def utc_iso(moment: datetime) -> str:
    """An aware moment as RFC 3339 UTC, the form BigQuery loads as TIMESTAMP."""
    if moment.tzinfo is None:
        raise ValueError("timestamps in the lake must be timezone-aware")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Lake:
    """Writes and reads answers in the bucket; the only module that knows the layout."""

    def __init__(self, store: ObjectStore, bucket_name: str = "") -> None:
        """Bind to an object store; `bucket_name` is only used to build gs:// URIs."""
        self.store = store
        self.bucket_name = bucket_name or getattr(store, "bucket_name", "")

    def uri(self, name: str) -> str:
        """gs://bucket/name - what a BigQuery load job reads."""
        return f"gs://{self.bucket_name}/{name}"

    def put_answer(
        self, table: str, ingestion_date: date, key: str, envelope: Mapping[str, Any]
    ) -> PutResult:
        """Write one envelope as one line of JSON; same question and day -> same object.

        Raises:
            ValueError: if the envelope's fields are not exactly the table's.
        """
        expected = ENVELOPE_FIELDS[table]
        if tuple(envelope) != expected:
            raise ValueError(
                f"{table} envelope fields {tuple(envelope)} differ from the table {expected}"
            )
        name = object_name(table, ingestion_date, key)
        new_hash = str(envelope.get("payload_hash") or envelope.get("image_sha256") or "")
        previous = self.store.metadata(name)
        # One JSON document per line, UTF-8, no pretty-printing: the form a
        # BigQuery NEWLINE_DELIMITED_JSON load expects.
        line = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")) + "\n"
        self.store.write(
            name,
            line.encode("utf-8"),
            "application/x-ndjson",
            {"payload_hash": new_hash, "run_id": str(envelope.get("run_id") or "")},
        )
        if previous is None:
            action = "INSERTED"
        else:
            action = "UNCHANGED" if previous.get("payload_hash") == new_hash else "UPDATED"
        return PutResult(name=name, action=action, payload_hash=new_hash)

    def put_image(self, key: str, body: bytes, content_type: str) -> str:
        """Store a crest image as received; returns its object name."""
        if not KEY.fullmatch(key):
            raise ValueError(f"image key {key!r} is not a lake key")
        name = f"{RAW_PREFIX}/{CREST_IMAGE_TABLE}/{key}"
        self.store.write(
            name, body, content_type, {"image_sha256": hashlib.sha256(body).hexdigest()}
        )
        return name

    def list_answers(self, table: str, ingestion_date: date | None = None) -> list[LakeObject]:
        """Every answer of a table, or of one day - from names only."""
        prefix = f"{RAW_PREFIX}/{table}/"
        if ingestion_date is not None:
            prefix += f"ingestion_date={ingestion_date.isoformat()}/"
        found = (parse_object_name(name) for name in self.store.list(prefix))
        return [obj for obj in found if obj is not None and obj.table == table]

    def ingestion_dates(self, table: str) -> list[date]:
        """The days that hold at least one answer of a table, oldest first."""
        return sorted({obj.ingestion_date for obj in self.list_answers(table)})

    def read_answer(self, obj: LakeObject | str) -> dict[str, Any]:
        """The envelope of one answer."""
        name = obj.name if isinstance(obj, LakeObject) else obj
        return json.loads(self.store.read(name).decode("utf-8"))

    def newest_per_key(self, table: str, until: date) -> dict[str, LakeObject]:
        """For every question, its newest answer stored on or before `until`."""
        newest: dict[str, LakeObject] = {}
        for obj in self.list_answers(table):
            if obj.ingestion_date > until:
                continue
            kept = newest.get(obj.key)
            if kept is None or obj.ingestion_date > kept.ingestion_date:
                newest[obj.key] = obj
        return newest


# --------------------------------------------------------------------------
# Envelopes: one builder per raw table, fields in table order
# --------------------------------------------------------------------------


def football_envelope(
    *,
    source: str,
    endpoint: str,
    request_params: Mapping[str, Any],
    request_url: str,
    ingestion_date: date,
    ingested_at: datetime,
    run_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """One football-data.org answer (raw.football_data)."""
    return {
        "source": source,
        "endpoint": endpoint,
        "request_params": dict(sorted(request_params.items())),
        "request_url": request_url,
        "ingestion_date": ingestion_date.isoformat(),
        "ingested_at": utc_iso(ingested_at),
        "run_id": run_id,
        "payload_hash": hash_payload(payload),
        "record_count": count_records(payload),
        "payload": payload,
    }


def forecast_envelope(
    *,
    source: str,
    endpoint: str,
    venue_team_id: int,
    request_params: Mapping[str, Any],
    request_url: str,
    ingestion_date: date,
    ingested_at: datetime,
    run_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """One Open-Meteo forecast for one venue (raw.open_meteo)."""
    return {
        "source": source,
        "endpoint": endpoint,
        "venue_team_id": venue_team_id,
        "request_params": dict(sorted(request_params.items())),
        "request_url": request_url,
        "ingestion_date": ingestion_date.isoformat(),
        "ingested_at": utc_iso(ingested_at),
        "run_id": run_id,
        "payload_hash": hash_payload(payload),
        "payload": payload,
    }


def venue_envelope(
    *,
    source: str,
    endpoint: str,
    team_id: int,
    request_params: Mapping[str, Any],
    request_url: str,
    ingestion_date: date,
    ingested_at: datetime,
    run_id: str,
    review_status: str,
    review_note: str,
    timezone_name: str | None,
    payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """One OpenStreetMap answer for one club's stadium (raw.osm_venues)."""
    body = payload or {}
    return {
        "source": source,
        "endpoint": endpoint,
        "team_id": team_id,
        "request_params": dict(sorted(request_params.items())),
        "request_url": request_url,
        "ingestion_date": ingestion_date.isoformat(),
        "ingested_at": utc_iso(ingested_at),
        "run_id": run_id,
        "payload_hash": hash_payload(body),
        "review_status": review_status,
        "review_note": review_note,
        "timezone": timezone_name or None,
        "payload": body,
    }


def odds_envelope(
    *,
    source: str,
    endpoint: str,
    request_params: Mapping[str, Any],
    request_url: str,
    ingestion_date: date,
    fetched_at: datetime,
    run_id: str,
    payload: list[dict[str, Any]],
    requests_remaining: int | None,
    requests_used: int | None,
    requests_last: int | None,
) -> dict[str, Any]:
    """One fetch from The Odds API (raw.odds_api); `ingested_at` is the fetch time."""
    request_key = odds_request_key(endpoint, request_params)
    return {
        "source": source,
        "endpoint": endpoint,
        "request_key": request_key,
        "fetch_key": odds_fetch_key(request_key, fetched_at),
        "request_params": dict(sorted(request_params.items())),
        "request_url": request_url,
        "ingestion_date": ingestion_date.isoformat(),
        "ingested_at": utc_iso(fetched_at),
        "run_id": run_id,
        # The same hash as the local raw zone's (deng.sources.the_odds_api.store).
        "payload_hash": hash_payload({"events": payload}),
        "event_count": len(payload),
        "requests_remaining": requests_remaining,
        "requests_used": requests_used,
        "requests_last": requests_last,
        "payload": payload,
    }


def crest_envelope(
    *,
    crest_url: str,
    team_id: int,
    content_type: str,
    body: bytes,
    image_object: str,
    ingestion_date: date,
    fetched_at: datetime,
    run_id: str,
) -> dict[str, Any]:
    """The record of one stored crest image (raw.team_crests); the bytes stay in the bucket."""
    return {
        "crest_url": crest_url,
        "team_id": team_id,
        "content_type": content_type,
        "image_sha256": hashlib.sha256(body).hexdigest(),
        "byte_size": len(body),
        "image_object": image_object,
        "ingestion_date": ingestion_date.isoformat(),
        "fetched_at": utc_iso(fetched_at),
        "run_id": run_id,
    }


def odds_request_key(endpoint: str, request_params: Mapping[str, Any]) -> str:
    """One odds *question*: the sport plus the parameters (regions, market, bookmakers)."""
    sport = endpoint.strip("/").split("/")[1] if endpoint.startswith("sports/") else endpoint
    return f"{sport}~{params_hash(request_params)}"


def odds_fetch_key(request_key: str, fetched_at: datetime) -> str:
    """One odds *fetch*: the question plus the second it was asked."""
    return f"{request_key}~{fetched_at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"


def fetch_time(fetch_key: str) -> datetime:
    """The fetch time encoded in an odds key."""
    return datetime.strptime(fetch_key.rsplit("~", 1)[1], "%Y%m%dT%H%M%SZ").replace(
        tzinfo=timezone.utc
    )
