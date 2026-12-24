"""Downloads with progress, resume and retries, and checksum checks."""

from __future__ import annotations

import hashlib
import http.client
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .errors import JobCancelled, SetupError

Progress = Callable[[int], None]
Transfer = Callable[[int, int | None], None]  # (done_bytes, total_bytes)
Speed = Callable[[int], None]  # bytes per second
CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")


class Download:
    """One file from a URL, with progress, resume and retries."""

    RETRIES = 3
    RETRY_DELAY_SEC = 2
    TIMEOUT_SEC = 30
    CHUNK = 64 * 1024
    VERIFY_CHUNK = 1024 * 1024
    USER_AGENT = "bfme-installer"
    SPEED_INTERVAL_SEC = 1.0  # how often the speed is measured and reported

    def __init__(
        self,
        url: str,
        dest: Path,
        on_progress: Progress | None = None,
        cancel: threading.Event | None = None,
        on_speed: Speed | None = None,
        expected_size: int | None = None,
        on_transfer: Transfer | None = None,
    ) -> None:
        self.url = url
        self.dest = dest
        self.on_progress = on_progress
        self.cancel = cancel
        self.on_speed = on_speed
        self.expected_size = expected_size
        self.on_transfer = on_transfer

    def run(self) -> None:
        """Fetch url to dest. The data goes to dest.part first, so an interrupted download is never taken for the file.
        on_progress gets the percent done when the server gives the size; on_speed gets the speed, about once a second."""
        dest = self.dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")

        for attempt in range(self.RETRIES + 1):
            try:
                self._fetch(part)
                part.replace(dest)
                return

            except urllib.error.HTTPError as error:
                # The part file is already whole, or the file changed on the server: start over.
                if error.code == 416:
                    part.unlink(missing_ok=True)
                # A missing file does not come back by asking again.
                elif 400 <= error.code < 500:
                    raise SetupError(f"Could not download {dest.name}: {error}") from error

                failure = error

            except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
                failure = error

            if attempt == self.RETRIES:
                raise SetupError(f"Could not download {dest.name}: {failure}") from failure

            if self.cancel is not None:
                if self.cancel.wait(self.RETRY_DELAY_SEC):
                    raise JobCancelled()
            else:
                time.sleep(self.RETRY_DELAY_SEC)

    def _fetch(self, part: Path) -> None:
        """One try. Carries on from what an earlier try left in the part file."""
        on_progress = self.on_progress
        on_transfer = self.on_transfer
        on_speed = self.on_speed
        cancel = self.cancel
        expected = self.expected_size
        start = part.stat().st_size if part.exists() else 0

        if expected is not None:
            if start == expected:
                if on_progress is not None:
                    on_progress(100)
                if on_transfer is not None:
                    on_transfer(expected, expected)
                return
            if start > expected:
                part.unlink(missing_ok=True)
                start = 0

        headers = {"User-Agent": self.USER_AGENT}

        if start:
            headers["Range"] = f"bytes={start}-"

        with urllib.request.urlopen(
            urllib.request.Request(self.url, headers=headers), timeout=self.TIMEOUT_SEC
        ) as response:
            raw_length = response.headers.get("Content-Length")
            length = int(raw_length) if raw_length and raw_length.isdigit() else None

            if start and response.status == 206:
                content_range = response.headers.get("Content-Range")
                if content_range is not None:
                    match = CONTENT_RANGE.match(content_range.strip())
                    if match is None or int(match.group(1)) != start:
                        raise OSError(f"Unexpected Content-Range for {self.dest.name}: {content_range}")
                    if expected is not None and match.group(3) != "*" and int(match.group(3)) != expected:
                        raise OSError(f"File size changed while resuming {self.dest.name}.")
                if length is not None and expected is not None and start + length != expected:
                    raise OSError(f"Unexpected partial size for {self.dest.name} ({start + length} of {expected}).")
                total = start + length if length is not None else expected
            else:
                # A server that ignores the range sends the whole file again; refuse to clobber a partial download
                # with a wrong-sized response (such as an expired mirror link returning an HTML page).
                if start and expected is not None and length != expected:
                    raise OSError(f"Server did not resume {self.dest.name} (HTTP {response.status}, {length} bytes).")
                if not start and expected is not None and length is not None and length != expected:
                    raise OSError(f"Unexpected size for {self.dest.name} ({length} of {expected} bytes).")
                start = 0
                total = length if length is not None else expected

            mode = "ab" if start else "wb"

            with open(part, mode) as out:
                done = start
                last = -1
                last_transfer_done = -1

                if start:
                    if total:
                        last = min(100, done * 100 // total)
                        if on_progress is not None:
                            on_progress(last)
                    if on_transfer is not None:
                        on_transfer(done, total)
                        last_transfer_done = done

                # The speed counts only what arrives now, not what an earlier try left in the part file.
                sample_time = time.monotonic()
                sample_done = done
                last_transfer_time = sample_time

                while True:
                    if cancel is not None and cancel.is_set():
                        raise JobCancelled()

                    chunk = response.read(self.CHUNK)

                    if not chunk:
                        break

                    out.write(chunk)
                    done += len(chunk)

                    percent_changed = False
                    # Without a size from the server there is no progress, so the wizard shows "working".
                    if total:
                        percent = min(100, done * 100 // total)

                        if percent != last:
                            percent_changed = True
                            last = percent
                            if on_progress is not None:
                                on_progress(percent)

                    now = time.monotonic()

                    if on_transfer is not None and (
                        percent_changed or now - last_transfer_time >= self.SPEED_INTERVAL_SEC
                    ):
                        on_transfer(done, total)
                        last_transfer_done = done
                        last_transfer_time = now

                    if on_speed is not None and now - sample_time >= self.SPEED_INTERVAL_SEC:
                        elapsed = max(now - sample_time, 0.001)
                        on_speed(int((done - sample_done) / elapsed))
                        sample_time = now
                        sample_done = done

                if on_transfer is not None and done > 0 and done != last_transfer_done:
                    on_transfer(done, total)

        # http.client.HTTPResponse.read(n) returns b"" on premature EOF without raising, so check the total.
        if total is not None and done < total:
            raise OSError(f"Download ended early ({done} of {total} bytes).")
        if expected is not None and done != expected:
            raise OSError(f"Download size mismatch ({done} of {expected} bytes).")

    @classmethod
    def verify_sha256(
        cls,
        path: Path,
        expected: str,
        cancel: threading.Event | None = None,
        on_progress: Progress | None = None,
    ) -> None:
        """Delete the file and fail when its SHA-256 is not the expected one."""
        cls._verify(path, expected, hashlib.sha256(), cancel=cancel, on_progress=on_progress)

    @classmethod
    def verify_md5(
        cls,
        path: Path,
        expected: str,
        cancel: threading.Event | None = None,
        on_progress: Progress | None = None,
    ) -> None:
        """Delete the file and fail when its MD5 is not the expected one. ModDB gives only an MD5."""
        cls._verify(path, expected, hashlib.md5(), cancel=cancel, on_progress=on_progress)

    @classmethod
    def _verify(
        cls,
        path: Path,
        expected: str,
        digest,
        cancel: threading.Event | None = None,
        on_progress: Progress | None = None,
    ) -> None:
        """Verify the file's checksum. Delete it and raise an error if it does not match the expected value."""
        if cancel is not None and cancel.is_set():
            raise JobCancelled()

        total = path.stat().st_size if on_progress is not None else 0
        done = 0
        last = -1

        if total and on_progress is not None:
            on_progress(0)
            last = 0

        with open(path, "rb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    raise JobCancelled()

                block = f.read(cls.VERIFY_CHUNK)

                if not block:
                    break

                digest.update(block)
                done += len(block)

                if total and on_progress is not None:
                    percent = min(100, done * 100 // total)

                    if percent != last:
                        on_progress(percent)
                        last = percent

        got = digest.hexdigest()

        if got != expected:
            path.unlink()
            raise SetupError(f"Checksum mismatch for {path.name} (expected {expected}, got {got}).")
