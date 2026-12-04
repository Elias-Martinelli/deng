"""The Cloud Storage client the pipeline builds (deng.cloud.clients) - no cloud needed.

Claim defended: every request to Cloud Storage goes over its own connection, so
a run never depends on one long-lived connection staying fast (in Cloud Shell
it does not - docs/cloud-runbook.md, Troubleshooting).
"""

import pytest

storage = pytest.importorskip("google.cloud.storage", reason="cloud extra not installed")

from google.auth.credentials import AnonymousCredentials  # noqa: E402

from deng.cloud.clients import without_connection_reuse  # noqa: E402


def test_every_storage_request_asks_for_its_own_connection() -> None:
    client = storage.Client(project="deng-test", credentials=AnonymousCredentials())

    without_connection_reuse(client)

    # Uploads, downloads, listings and metadata all go through this one session.
    assert client._http.headers["Connection"] == "close"
