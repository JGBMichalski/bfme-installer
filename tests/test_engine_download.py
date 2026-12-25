"""engine.download: what the setup script's download and verify_sha256 did."""

import hashlib
import http.client
import socket
import threading

import pytest

from bfme_wizard.engine import download as download_module
from bfme_wizard.engine.download import Download
from bfme_wizard.engine.errors import JobCancelled, SetupError

DATA = bytes(range(256)) * 4096  # 1 MiB: several chunks


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(Download, "RETRY_DELAY_SEC", 0)


def test_the_file_arrives_whole_with_progress_up_to_100(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    seen = []
    dest = tmp_path / "sub" / "f.bin"

    Download(file_server.url("/f.bin"), dest, seen.append).run()

    assert dest.read_bytes() == DATA
    assert not (tmp_path / "sub" / "f.bin.part").exists()
    assert seen == sorted(set(seen))
    assert seen[-1] == 100


def test_without_a_size_there_is_no_progress(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    file_server.no_length = True
    seen = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", seen.append).run()

    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert seen == []


def test_a_part_file_is_carried_on_from(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    (tmp_path / "f.bin.part").write_bytes(DATA[:1000])

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert file_server.requests == [("/f.bin", "bytes=1000-")]


def test_a_server_that_ignores_the_range_still_gives_the_right_file(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    file_server.ignore_range = True
    (tmp_path / "f.bin.part").write_bytes(b"stale")

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert (tmp_path / "f.bin").read_bytes() == DATA


def test_a_whole_part_file_that_the_server_refuses_to_resume_is_fetched_again(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    (tmp_path / "f.bin.part").write_bytes(DATA + b"extra")

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert (tmp_path / "f.bin").read_bytes() == DATA


def test_a_server_error_is_retried(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    file_server.failures = [500, 503]

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert len(file_server.requests) == 3


def test_it_gives_up_after_three_retries(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    file_server.failures = [500] * 10

    with pytest.raises(SetupError, match="Could not download f.bin"):
        Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert len(file_server.requests) == 4
    assert not (tmp_path / "f.bin").exists()


def test_a_missing_file_is_not_asked_for_again(file_server, tmp_path):
    with pytest.raises(SetupError, match="Could not download f.bin"):
        Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert len(file_server.requests) == 1


def test_no_server_is_an_error(tmp_path):
    with pytest.raises(SetupError, match="Could not download f.bin"):
        Download("http://127.0.0.1:1/f.bin", tmp_path / "f.bin").run()


def test_cancel_stops_it_and_leaves_no_file(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(JobCancelled):
        Download(file_server.url("/f.bin"), tmp_path / "f.bin", cancel=cancel).run()

    assert not (tmp_path / "f.bin").exists()


def test_a_matching_checksum_keeps_the_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)

    Download.verify_sha256(path, hashlib.sha256(DATA).hexdigest())

    assert path.exists()


def test_a_wrong_checksum_deletes_the_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)

    with pytest.raises(SetupError, match="Checksum mismatch for f.bin"):
        Download.verify_sha256(path, "0" * 64)

    assert not path.exists()


def test_every_request_names_the_app_not_python(file_server, tmp_path):
    # The AIO Launcher's server answers Python's own User-Agent with 403 Forbidden.
    file_server.files["/f.bin"] = DATA
    (tmp_path / "f.bin.part").write_bytes(DATA[:1000])

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert file_server.agents == ["bfme-installer"]


class Clock:
    """A clock that moves one second each time it is read, so a measured speed is the bytes of one look."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 1.0
        return self.now


def test_the_speed_is_reported_about_once_a_second(file_server, tmp_path, monkeypatch):
    file_server.files["/f.bin"] = DATA
    monkeypatch.setattr(download_module.time, "monotonic", Clock())
    speeds = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", on_speed=speeds.append).run()

    # One chunk arrives between two readings of the clock, one second apart.
    assert speeds
    assert set(speeds) <= {Download.CHUNK}


def test_the_speed_counts_only_what_arrives_now(file_server, tmp_path, monkeypatch):
    file_server.files["/f.bin"] = DATA
    (tmp_path / "f.bin.part").write_bytes(DATA[:500_000])
    monkeypatch.setattr(download_module.time, "monotonic", Clock())
    speeds = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", on_speed=speeds.append).run()

    assert max(speeds) <= Download.CHUNK  # not the 500 000 bytes already there


def test_no_speed_is_measured_without_a_listener(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert (tmp_path / "f.bin").read_bytes() == DATA


def _run_raw_http_server(responses):
    """A one-shot TCP server that sends raw HTTP responses in order, so tests can simulate premature EOF."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.listen(5)
    seen_requests = []

    def serve():
        try:
            for payload in responses:
                conn, _ = sock.accept()
                req = conn.recv(4096).decode(errors="replace")
                seen_requests.append(req)
                conn.sendall(payload)
                conn.close()
        finally:
            sock.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{port}/f.bin", seen_requests, thread


def test_a_truncated_download_keeps_the_part_file_and_resumes_on_retry(tmp_path):
    cut = len(DATA) * 7 // 10
    url, requests, thread = _run_raw_http_server(
        [
            f"HTTP/1.1 200 OK\r\nContent-Length: {len(DATA)}\r\n\r\n".encode() + DATA[:cut],
            (
                f"HTTP/1.1 206 Partial Content\r\nContent-Length: {len(DATA) - cut}\r\n"
                f"Content-Range: bytes {cut}-{len(DATA) - 1}/{len(DATA)}\r\n\r\n"
            ).encode()
            + DATA[cut:],
        ]
    )
    seen = []
    dest = tmp_path / "f.bin"

    Download(url, dest, on_progress=seen.append, expected_size=len(DATA)).run()
    thread.join(timeout=5)

    assert dest.read_bytes() == DATA
    assert len(requests) == 2
    assert f"Range: bytes={cut}-" in requests[1]
    assert seen[-1] == 100


def test_a_truncated_download_that_runs_out_of_retries_preserves_the_part_file(tmp_path):
    cut = 200_000
    url, _requests, thread = _run_raw_http_server(
        [
            f"HTTP/1.1 200 OK\r\nContent-Length: {len(DATA)}\r\n\r\n".encode() + DATA[:cut],
            *(
                [f"HTTP/1.1 206 Partial Content\r\nContent-Length: {len(DATA) - cut}\r\n\r\n".encode()]
                * Download.RETRIES
            ),
        ]
    )
    dest = tmp_path / "f.bin"

    with pytest.raises(SetupError, match="Download ended early"):
        Download(url, dest, expected_size=len(DATA)).run()
    thread.join(timeout=5)

    assert not dest.exists()
    assert (tmp_path / "f.bin.part").read_bytes() == DATA[:cut]


def test_a_wrong_sized_200_response_does_not_overwrite_a_partial_download(tmp_path):
    part = tmp_path / "f.bin.part"
    part.write_bytes(DATA[:700_000])
    error_page = b"<html>Mirror link expired</html>"
    url, _requests, thread = _run_raw_http_server(
        [f"HTTP/1.1 200 OK\r\nContent-Length: {len(error_page)}\r\n\r\n".encode() + error_page] * (Download.RETRIES + 1)
    )

    with pytest.raises(SetupError, match="did not resume"):
        Download(url, tmp_path / "f.bin", expected_size=len(DATA)).run()
    thread.join(timeout=5)

    assert not (tmp_path / "f.bin").exists()
    assert part.read_bytes() == DATA[:700_000]


def test_an_already_complete_part_file_finishes_without_requesting_range_416(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    (tmp_path / "f.bin.part").write_bytes(DATA)
    seen = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", on_progress=seen.append, expected_size=len(DATA)).run()

    assert (tmp_path / "f.bin").read_bytes() == DATA
    assert file_server.requests == []
    assert seen == [100]


def test_a_wrong_content_range_does_not_corrupt_the_part_file(tmp_path):
    part = tmp_path / "f.bin.part"
    part.write_bytes(DATA[:1000])
    url, _requests, thread = _run_raw_http_server(
        [
            (
                f"HTTP/1.1 206 Partial Content\r\nContent-Length: {len(DATA)}\r\n"
                f"Content-Range: bytes 0-{len(DATA) - 1}/{len(DATA)}\r\n\r\n"
            ).encode()
            + DATA
        ]
        * (Download.RETRIES + 1)
    )

    with pytest.raises(SetupError, match="Unexpected Content-Range"):
        Download(url, tmp_path / "f.bin", expected_size=len(DATA)).run()
    thread.join(timeout=5)

    assert part.read_bytes() == DATA[:1000]


def test_http_exception_is_retried(file_server, tmp_path, monkeypatch):
    file_server.files["/f.bin"] = DATA
    real_urlopen = download_module.urllib.request.urlopen
    calls = 0

    def flaky_urlopen(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise http.client.IncompleteRead(b"partial", 100)
        return real_urlopen(*args, **kwargs)

    monkeypatch.setattr(download_module.urllib.request, "urlopen", flaky_urlopen)

    Download(file_server.url("/f.bin"), tmp_path / "f.bin").run()

    assert calls == 2
    assert (tmp_path / "f.bin").read_bytes() == DATA


def test_resuming_reports_progress_from_what_is_already_downloaded(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    half = len(DATA) // 2
    (tmp_path / "f.bin.part").write_bytes(DATA[:half])
    seen = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", on_progress=seen.append, expected_size=len(DATA)).run()

    assert seen[0] == 50
    assert seen[-1] == 100


def test_verify_sha256_reports_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(Download, "VERIFY_CHUNK", 256 * 1024)
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)
    seen = []

    Download.verify_sha256(path, hashlib.sha256(DATA).hexdigest(), on_progress=seen.append)

    assert seen[0] == 0
    assert seen == sorted(set(seen))
    assert seen[-1] == 100
    assert len(seen) > 2


def test_verify_md5_reports_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(Download, "VERIFY_CHUNK", 256 * 1024)
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)
    seen = []

    Download.verify_md5(path, hashlib.md5(DATA).hexdigest(), on_progress=seen.append)

    assert seen[0] == 0
    assert seen == sorted(set(seen))
    assert seen[-1] == 100
    assert len(seen) > 2


def test_verify_sha256_stops_when_cancelled_and_keeps_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(Download, "VERIFY_CHUNK", 256 * 1024)
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)

    already = threading.Event()
    already.set()
    with pytest.raises(JobCancelled):
        Download.verify_sha256(path, "0" * 64, cancel=already)
    assert path.exists()

    mid = threading.Event()

    def stop_midway(percent: int) -> None:
        if percent >= 25:
            mid.set()

    with pytest.raises(JobCancelled):
        Download.verify_sha256(path, "0" * 64, cancel=mid, on_progress=stop_midway)

    assert path.exists()


def test_verify_md5_stops_when_cancelled_and_keeps_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(Download, "VERIFY_CHUNK", 256 * 1024)
    path = tmp_path / "f.bin"
    path.write_bytes(DATA)
    cancel = threading.Event()

    def stop_midway(percent: int) -> None:
        if percent >= 25:
            cancel.set()

    with pytest.raises(JobCancelled):
        Download.verify_md5(path, "0" * 32, cancel=cancel, on_progress=stop_midway)

    assert path.exists()


def test_on_transfer_reports_done_and_total_bytes(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    seen = []

    Download(file_server.url("/f.bin"), tmp_path / "f.bin", on_transfer=lambda d, t: seen.append((d, t))).run()

    assert seen
    assert all(total == len(DATA) for _, total in seen)
    assert [done for done, _ in seen] == sorted(done for done, _ in seen)
    assert seen[-1] == (len(DATA), len(DATA))


def test_on_transfer_reports_bytes_without_content_length(file_server, tmp_path, monkeypatch):
    file_server.files["/f.bin"] = DATA
    file_server.no_length = True
    monkeypatch.setattr(download_module.time, "monotonic", Clock())
    percents = []
    transfers = []

    Download(
        file_server.url("/f.bin"),
        tmp_path / "f.bin",
        on_progress=percents.append,
        on_transfer=lambda d, t: transfers.append((d, t)),
    ).run()

    assert percents == []
    assert transfers
    assert all(total is None for _, total in transfers)
    assert transfers[-1] == (len(DATA), None)


def test_on_transfer_reports_resumed_and_already_complete_bytes(file_server, tmp_path):
    file_server.files["/f.bin"] = DATA
    half = len(DATA) // 2
    (tmp_path / "f.bin.part").write_bytes(DATA[:half])
    seen = []

    Download(
        file_server.url("/f.bin"),
        tmp_path / "f.bin",
        expected_size=len(DATA),
        on_transfer=lambda d, t: seen.append((d, t)),
    ).run()

    assert seen[0] == (half, len(DATA))
    assert seen[-1] == (len(DATA), len(DATA))

    # Already complete part file reports immediately without network requests.
    (tmp_path / "complete.bin.part").write_bytes(DATA)
    complete_seen = []
    Download(
        file_server.url("/f.bin"),
        tmp_path / "complete.bin",
        expected_size=len(DATA),
        on_transfer=lambda d, t: complete_seen.append((d, t)),
    ).run()

    assert complete_seen == [(len(DATA), len(DATA))]
