"""How the pipeline talks to Cloud Storage (deng.cloud.clients, deng.cloud.lake) - no cloud needed.

Claims defended: every request goes over its own connection, and a request that
stalls is cut short and retried, so a run depends neither on one long-lived
connection staying fast nor on every single request answering promptly (in
Cloud Shell neither holds - docs/cloud-runbook.md, Troubleshooting).
"""

from typing import Any

import pytest

storage = pytest.importorskip("google.cloud.storage", reason="cloud extra not installed")

from google.auth.credentials import AnonymousCredentials  # noqa: E402

from deng.cloud.clients import without_connection_reuse  # noqa: E402
from deng.cloud.lake import REQUEST_TIMEOUT, RETRY_BUDGET_SECONDS, GcsObjectStore  # noqa: E402


def test_every_storage_request_asks_for_its_own_connection() -> None:
    client = storage.Client(project="deng-test", credentials=AnonymousCredentials())

    without_connection_reuse(client)

    # Uploads, downloads, listings and metadata all go through this one session.
    assert client._http.headers["Connection"] == "close"


class _Recorder:
    """Stands in for client, bucket and blob; records the keyword arguments of each call."""

    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.name = "raw/x.json"
        self.metadata: dict[str, str] = {}

    def bucket(self, name: str) -> "_Recorder":
        return self

    def blob(self, name: str) -> "_Recorder":
        return self

    def upload_from_string(self, data: bytes, **kwargs: Any) -> None:
        self.calls["write"] = kwargs

    def download_as_bytes(self, **kwargs: Any) -> bytes:
        self.calls["read"] = kwargs
        return b"{}"

    def get_blob(self, name: str, **kwargs: Any) -> "_Recorder":
        self.calls["metadata"] = kwargs
        return self

    def list_blobs(self, bucket: Any, **kwargs: Any) -> list["_Recorder"]:
        self.calls["list"] = kwargs
        return [self]


def test_every_lake_request_is_cut_short_when_it_stalls_and_retried() -> None:
    fake = _Recorder()
    store = GcsObjectStore(fake, "deng-test-lake")

    store.write("raw/x.json", b"{}", "application/json", {})
    store.read("raw/x.json")
    store.metadata("raw/x.json")
    store.list("raw/")

    assert set(fake.calls) == {"write", "read", "metadata", "list"}
    for operation, kwargs in fake.calls.items():
        assert kwargs["timeout"] == REQUEST_TIMEOUT, operation
        assert kwargs["retry"].timeout == RETRY_BUDGET_SECONDS, operation
        # Still the library's policy: transient errors only, not a 403 or a 404.
        assert kwargs["retry"]._predicate is storage.retry.DEFAULT_RETRY._predicate, operation
