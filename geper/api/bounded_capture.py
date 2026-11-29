"""
JOB-08: capture a child process's stream with BOUNDED memory AND BOUNDED disk.

An engine that wrote 400 MB to stderr through a pipe made the worker's memory grow by about 1.2 GB (the pipe buffered whole,
text decoding and the result copied it). Sending stderr to a file fixed the memory but left the file unbounded: a runaway
engine can still fill the output volume (JOB-06/JOB-10) with log lines. This reader sits between the two:

  * the FIRST `head_bytes` are written to the file as they arrive (the start of a log is where configuration and the first
    error are);
  * everything after that is counted and discarded, except a rolling `tail_bytes` window kept in memory;
  * `close()` appends `[... N bytes omitted ...]` and the tail, so the END of the stream (where a traceback is) is always on
    disk and `tail()` can answer without reading the file.

Memory held is at most `tail_bytes` plus one read chunk; the file is at most `head_bytes + tail_bytes` plus a short marker.
The child gets the WRITE end of an `os.pipe()` that this object creates: `Popen.stderr` stays None, so `communicate()` and
`wait()` behave as for a child with no pipe, and the object works with any stand-in process.
"""

from __future__ import annotations

import os
import threading
from typing import Optional

DEFAULT_HEAD_BYTES = 4 * 1024 * 1024
DEFAULT_TAIL_BYTES = 64 * 1024
_CHUNK = 64 * 1024


class BoundedStreamCapture:
    def __init__(
        self, path: str, *, head_bytes: int = DEFAULT_HEAD_BYTES, tail_bytes: int = DEFAULT_TAIL_BYTES
    ) -> None:
        self.path = path
        self.head_bytes = max(0, int(head_bytes))
        self.tail_bytes = max(1, int(tail_bytes))
        self.total_bytes = 0
        self.omitted_bytes = 0
        self._tail = bytearray()
        self._read_fd, self._write_fd = os.pipe()
        self._file = open(path, "wb")
        self._thread = threading.Thread(target=self._pump, name="engine-stderr-capture", daemon=True)
        self._closed = False
        self._started = False

    # -- the child's end ----------------------------------------------------------------------------------------------

    @property
    def child_fd(self) -> int:
        """The descriptor to hand the child as its stderr (valid until `parent_done()`)."""
        return self._write_fd

    def start(self) -> None:
        self._started = True
        self._thread.start()

    def parent_done(self) -> None:
        """Close this process's copy of the child's write end, once the child is spawned. The reader then sees end-of-file
        as soon as the child (and anything it forked) has closed its own copies."""
        if self._write_fd >= 0:
            try:
                os.close(self._write_fd)
            finally:
                self._write_fd = -1

    # -- the reader ---------------------------------------------------------------------------------------------------

    def _account(self, data: bytes, kept: int) -> None:
        self._tail += data
        if len(self._tail) > self.tail_bytes:
            del self._tail[: len(self._tail) - self.tail_bytes]
        self.total_bytes += len(data)
        self.omitted_bytes += len(data) - kept

    def _take(self, data: bytes) -> None:
        room = max(0, self.head_bytes - self.total_bytes)
        kept = min(room, len(data))
        if kept:
            self._file.write(data[:kept])  # may raise OSError before any counter has moved
        self._account(data, kept)

    def _pump(self) -> None:
        # A blocking read, not select(): select() does not work on pipe descriptors on Windows, which this project also
        # runs on. The thread is a daemon; `finish` does not wait for it past a timeout.
        file_ok = True
        while True:
            try:
                data = os.read(self._read_fd, _CHUNK)
            except OSError:
                return
            if not data:
                return
            if file_ok:
                try:
                    self._take(data)
                    continue
                except (OSError, ValueError):  # ValueError: finish() closed the file under a straggler
                    # The capture file cannot be written (full disk): keep draining so the child is never blocked on a full
                    # pipe, keep the tail in memory, stop writing.
                    file_ok = False
            self._account(data, 0)

    def finish(self, join_timeout: float = 10.0) -> None:
        """The child is gone: let the reader drain what is left, then write the omission marker and the tail and release
        everything. A grandchild that still holds the pipe open is waited for at most `join_timeout`. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        self.parent_done()
        if self._started:
            self._thread.join(timeout=join_timeout)
        drained = not self._thread.is_alive()
        try:
            if self.omitted_bytes:
                self._file.write(
                    f"\n[... {self.omitted_bytes} bytes omitted by GEPER; the end of the stream follows ...]\n".encode()
                )
                self._file.write(bytes(self._tail)[-min(self.omitted_bytes, len(self._tail)) :])
            self._file.flush()
        except OSError:
            pass
        finally:
            try:
                self._file.close()
            except OSError:
                pass
            if drained:  # never close a descriptor another thread is still blocked reading
                try:
                    os.close(self._read_fd)
                except OSError:
                    pass

    def tail(self, size: int = 500) -> str:
        """The last `size` bytes of the stream as text ('' when nothing was written)."""
        return bytes(self._tail)[-size:].decode("utf-8", errors="replace").strip()


def open_capture(
    path: str, *, head_bytes: Optional[int] = None, tail_bytes: Optional[int] = None
) -> BoundedStreamCapture:
    return BoundedStreamCapture(
        path,
        head_bytes=DEFAULT_HEAD_BYTES if head_bytes is None else head_bytes,
        tail_bytes=DEFAULT_TAIL_BYTES if tail_bytes is None else tail_bytes,
    )
