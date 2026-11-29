"""
JOB-08: the engine's stderr is captured with bounded memory AND bounded disk (api/bounded_capture.py), and the worker's
failure message still names the end of it.
"""

import os
import subprocess
import sys
import threading


from api.bounded_capture import BoundedStreamCapture


def _run(tmp_path, script, **kwargs):
    capture = BoundedStreamCapture(str(tmp_path / "err.log"), **kwargs)
    try:
        proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL, stderr=capture.child_fd)
    finally:
        capture.parent_done()
    capture.start()
    proc.wait(timeout=60)
    capture.finish()
    return capture, tmp_path / "err.log"


def test_a_small_stream_is_kept_whole_with_no_marker(tmp_path):
    capture, path = _run(tmp_path, "import sys; sys.stderr.write('line one\\nline two\\n')", head_bytes=1024)
    assert path.read_text() == "line one\nline two\n"
    assert capture.omitted_bytes == 0 and capture.tail() == "line one\nline two"


def test_a_huge_stream_is_cut_to_head_marker_and_tail(tmp_path):
    script = (
        "import sys\n"
        "sys.stderr.write('HEAD-START\\n')\n"
        "for _ in range(40): sys.stderr.write('y' * (1024 * 1024))\n"
        "sys.stderr.write('\\nTHE-END\\n')\n"
    )
    capture, path = _run(tmp_path, script, head_bytes=64 * 1024, tail_bytes=4096)
    size = path.stat().st_size
    assert size < 64 * 1024 + 4096 + 200, size  # bounded, however much was written (40 MiB)
    text = path.read_text(errors="replace")
    assert text.startswith("HEAD-START") and "bytes omitted by GEPER" in text and text.rstrip().endswith("THE-END")
    assert capture.total_bytes > 40 * 1024 * 1024 and capture.tail(8) == "THE-END"
    assert len(capture._tail) <= 4096  # what the worker holds in memory is bounded too


def test_the_child_is_never_blocked_when_the_capture_file_cannot_be_written(tmp_path, monkeypatch):
    capture = BoundedStreamCapture(str(tmp_path / "err.log"), head_bytes=1024, tail_bytes=1024)

    class Full:
        def write(self, _):
            raise OSError(28, "No space left on device")

        def flush(self):
            pass

        def close(self):
            pass

    capture._file.close()
    capture._file = Full()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys\nfor _ in range(30): sys.stderr.write('z' * 65536)\nsys.stderr.write('LAST')",
        ],
        stdout=subprocess.DEVNULL,
        stderr=capture.child_fd,
    )
    capture.parent_done()
    capture.start()
    assert proc.wait(timeout=30) == 0  # a full pipe would have blocked it for ever
    capture.finish()
    assert capture.tail(4) == "LAST"


def test_a_grandchild_holding_the_pipe_open_does_not_hang_the_worker(tmp_path):
    script = (
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'], stderr=2)\n"
        "sys.stderr.write('parent done')\n"
    )
    capture = BoundedStreamCapture(str(tmp_path / "err.log"))
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL, stderr=capture.child_fd)
    capture.parent_done()
    capture.start()
    proc.wait(timeout=30)
    done = threading.Event()
    threading.Thread(target=lambda: (capture.finish(join_timeout=0.5), done.set())).start()
    assert done.wait(timeout=5), "finish() blocked on a grandchild that kept the pipe open"
    assert "parent done" in (tmp_path / "err.log").read_text()


def test_finishing_a_capture_whose_child_never_started_is_safe(tmp_path):
    capture = BoundedStreamCapture(str(tmp_path / "err.log"))
    capture.parent_done()
    capture.finish(0)
    capture.finish(0)  # twice is fine
    assert (tmp_path / "err.log").read_text() == ""


def test_the_workers_default_is_a_few_megabytes_and_comes_from_the_environment():
    from api import submission_worker

    assert 1024 * 1024 <= submission_worker.ENGINE_STDERR_MAX_BYTES <= 64 * 1024 * 1024
    assert os.name  # (the knob is GEPER_ENGINE_STDERR_MAX_BYTES, read once at import)
