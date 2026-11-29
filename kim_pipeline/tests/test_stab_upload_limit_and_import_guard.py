"""
TST-N08: the kim upload size limit (413) was exercised nowhere, nor was the removal of the partial file it leaves behind.
TST-N04: an import error INSIDE the application used to turn the whole API test module into a skip; the application must be
importable whenever FastAPI is.
"""

import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

# TST-N04: imported UNCONDITIONALLY once FastAPI is present. If the application cannot be imported, this module (and so the
# job) fails instead of reporting a skip.
import api.main as main_mod  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FASTQ = b"@r\nACGT\n+\nIIII\n"


@pytest.fixture
def small_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "_UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "_MAX_UPLOAD_MB", 1)
    return tmp_path


@pytest.fixture
def client():
    return TestClient(main_mod.app, raise_server_exceptions=False)


def _upload(client, size):
    body = (FASTQ * (size // len(FASTQ) + 1))[:size]
    return client.post(
        "/api/v1/upload/fastq", files={"file": ("big.fastq", io.BytesIO(body), "text/plain")}
    )


def test_an_upload_over_the_limit_is_413_and_leaves_no_partial_file(client, small_limit):
    response = _upload(client, 1024 * 1024 + 1)
    assert response.status_code == 413
    assert list(small_limit.iterdir()) == [], "the partial file must be removed"


def test_an_upload_exactly_at_the_limit_is_accepted_and_stored(client, small_limit):
    response = _upload(client, 1024 * 1024)
    assert response.status_code == 201
    (stored,) = list(small_limit.iterdir())
    assert stored.stat().st_size == 1024 * 1024


def test_the_application_imports_whenever_fastapi_does():
    assert main_mod.app is not None and main_mod._MAX_UPLOAD_MB >= 1


# JOB-14: a write that fails for ANY reason leaves no partial file (only the size cap used to remove it)


class _FailingUpload:
    """An upload whose body arrives in one good chunk and then fails, like a dropped connection or a full disk."""

    filename = "broken.fastq"

    def __init__(self, error):
        self._error = error
        self._sent = False

    async def read(self, size):
        if not self._sent:
            self._sent = True
            return b"@r\nACGT\n+\nIIII\n" * 10
        raise self._error


@pytest.mark.parametrize(
    "error",
    [
        OSError(28, "No space left on device"),
        ConnectionResetError("client went away"),
        RuntimeError("boom"),
    ],
)
def test_a_failed_write_leaves_no_partial_file_and_the_error_is_not_swallowed(small_limit, error):
    import asyncio

    with pytest.raises(type(error)):
        asyncio.run(main_mod._save_upload(_FailingUpload(error), (".fastq",)))
    assert list(small_limit.iterdir()) == []


def test_a_cancelled_upload_leaves_no_partial_file(small_limit):
    import asyncio

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main_mod._save_upload(_FailingUpload(asyncio.CancelledError()), (".fastq",)))
    assert list(small_limit.iterdir()) == []


def test_a_successful_upload_still_stores_exactly_one_file(client, small_limit):
    response = _upload(client, 4096)
    assert response.status_code == 201
    assert len(list(small_limit.iterdir())) == 1
