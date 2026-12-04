"""Clients for Cloud Storage and BigQuery - the real services or the local emulators.

Credentials come from Application Default Credentials (ADC), never from a file
this repository knows about: on a laptop `gcloud auth application-default login
--impersonate-service-account=...` (terraform/README.md), in a scheduled
environment the attached service account. Nothing here reads a key.

With STORAGE_EMULATOR_HOST / BIGQUERY_EMULATOR_HOST set, the same code talks
to fake-gcs-server and bigquery-emulator instead (`make cloud-emulators`), with
anonymous credentials - which is how a reviewer without a Google account, and
the integration tests, run the cloud path.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import requests

from deng.config import Settings

if TYPE_CHECKING:  # imported lazily below: the cloud extra is optional
    from google.cloud import bigquery, storage

# Errors that can succeed on a later attempt: Google's 429 and 5xx, and the
# network between us and Google. Everything else - 400 bad SQL, 403 missing
# permission, 404 missing bucket - fails the same way forever and must not be
# retried (deng.orchestration applies this split, like for the APIs).
TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})


def transient_errors() -> tuple[type[BaseException], ...]:
    """The exception classes the orchestrator may retry."""
    from google.api_core import exceptions as api
    from google.auth import exceptions as auth

    return (
        api.TooManyRequests,
        api.InternalServerError,
        api.BadGateway,
        api.ServiceUnavailable,
        api.GatewayTimeout,
        auth.TransportError,
        requests.ConnectionError,
        requests.Timeout,
    )


def storage_client(settings: Settings) -> storage.Client:
    """A Cloud Storage client for the configured project, or for the emulator."""
    from google.cloud import storage

    if settings.storage_emulator_host:
        from google.auth.credentials import AnonymousCredentials

        return storage.Client(
            project=settings.gcp_project_id or "deng-local",
            credentials=AnonymousCredentials(),
            client_options={"api_endpoint": settings.storage_emulator_host},
        )
    return without_connection_reuse(storage.Client(project=settings.gcp_project_id))


def without_connection_reuse(client: storage.Client) -> storage.Client:
    """Ask Cloud Storage for a new connection on every request.

    By default the client keeps one connection open and sends every request of
    a run through it. In Google Cloud Shell that connection gets slower with
    each request - 0.4 s, then 3 s, then 40 s for the same 80 KB object - until
    a read times out and the step fails (docs/cloud-runbook.md, Troubleshooting).
    A fresh connection per request costs one TLS handshake (about 0.1 s) and
    never stalls; for a batch run of a few hundred requests that is seconds.
    """
    client._http.headers["Connection"] = "close"
    return client


def bigquery_client(settings: Settings) -> bigquery.Client:
    """A BigQuery client for the configured project and location, or for the emulator."""
    from google.cloud import bigquery

    if settings.bigquery_emulator_host:
        from google.api_core.client_options import ClientOptions
        from google.auth.credentials import AnonymousCredentials

        return bigquery.Client(
            project=settings.gcp_project_id or "deng-local",
            credentials=AnonymousCredentials(),
            client_options=ClientOptions(api_endpoint=settings.bigquery_emulator_host),
        )
    # The location pins every job to the datasets' region (europe-west6), so a
    # job can never silently run - or move data - somewhere else.
    return bigquery.Client(project=settings.gcp_project_id, location=settings.gcp_region)
