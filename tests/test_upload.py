import http.server
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from urllib.parse import urlsplit

import pyarrow.parquet as pq
import pytest
from test_release import digest, edit_json, release_dir, run_release

KEYS = {"AWS_ACCESS_KEY_ID": "synthetic-id", "AWS_SECRET_ACCESS_KEY": "synthetic-secret"}


def run_upload(repo, endpoint, **variables):
    result = subprocess.run(
        [sys.executable, "-m", "src.release", "upload", "1.0.0", "--endpoint", endpoint],
        cwd=repo,
        env=os.environ | KEYS | variables,
        capture_output=True,
        text=True,
    )
    assert "Traceback" not in result.stderr
    assert not any(key in result.stdout + result.stderr for key in KEYS.values())
    return result


class Server:
    """Holds one bucket and refuses every object, or redirects it."""

    def __init__(self, exists=False, redirect=None, undeletable=False):
        self.exists, self.requests = exists, []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self, status, body=b"", **headers):
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_request(self):
                server.requests.append(f"{self.command} {self.path}")
                url = urlsplit(self.path)
                if self.command == "CONNECT" or url.path.count("/") > 1:
                    if redirect and self.headers["Host"].startswith("127."):
                        self.answer(307, Location=redirect + self.path)
                    else:  # A server may repeat the key in its message
                        self.answer(
                            403,
                            b"<Error><Code>AccessDenied</Code><Message>"
                            b"key synthetic-id synthetic-secret</Message></Error>",
                        )
                elif not server.exists and self.command != "PUT":
                    self.answer(404)
                elif self.command == "DELETE" and undeletable:
                    self.answer(403)
                elif self.command == "GET":
                    self.answer(200, b"<ListBucketResult></ListBucketResult>")
                else:
                    if self.command in ("PUT", "DELETE"):
                        server.exists = self.command == "PUT"
                    self.answer(200)

            do_HEAD = do_GET = do_PUT = do_POST = do_DELETE = do_CONNECT = handle_request

            def log_message(self, *_):
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def serve():
    servers = []

    def start(**options):
        servers.append(Server(**options))
        return servers[-1]

    yield start
    for server in servers:
        server.http.shutdown()
        server.http.server_close()


@pytest.fixture(scope="module")
def released_repo(built_repo, tmp_path_factory):
    repo = shutil.copytree(built_repo, tmp_path_factory.mktemp("released") / "repo")
    assert run_release(repo, "build", "1.0.0").returncode == 0
    return repo


@pytest.mark.parametrize(
    "endpoint",
    [
        "192.0.2.1:8333",
        "0.0.0.0:8333",
        "s3.amazonaws.com:443",
        # Names, even local ones: what they resolve to can change
        "localhost:8333",
        "127.0.0.1.example.com:8333",
        "127.0.0.1@192.0.2.1:8333",
        "user:synthetic-secret@127.0.0.1:8333",
        "http://127.0.0.1:8333",
        "127.0.0.1:8333/path",
        "127.0.0.1:8333@192.0.2.1",
        "127.0.0.1:8333\n",
        "127.1:8333",
        "0127.0.0.1:8333",
        "2130706433:8333",
        "[::]:8333",
        "[2001:db8::1]:8333",
        "[::ffff:192.0.2.1]:8333",
        "::1:8333",
        "127.0.0.1",
        "127.0.0.1:0",
        "127.0.0.1:65536",
        "",
    ],
)
def test_address_outside_the_machine_is_refused(endpoint):
    # From the root of this repo, where 1.0.0 may not exist: the address comes first
    result = run_upload(None, endpoint)
    assert result.returncode == 1
    assert "loopback" in result.stderr and "127.0.0.1:8333" in result.stderr


def test_missing_server_or_keys_is_reported(released_repo):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        endpoint = f"127.0.0.1:{unused.getsockname()[1]}"
    result = run_upload(released_repo, endpoint)
    assert result.returncode == 1
    assert f"Cannot use the S3 server at {endpoint}" in result.stderr

    result = run_upload(released_repo, endpoint, AWS_SECRET_ACCESS_KEY="")
    assert result.returncode == 1
    assert "AWS_SECRET_ACCESS_KEY" in result.stderr


def test_existing_bucket_is_left_alone(released_repo, serve):
    server = serve(exists=True)
    result = run_upload(released_repo, server.address)
    assert result.returncode == 1
    assert re.search(r"release-1\.0\.0-\w+ already exists", result.stderr)
    assert {request.split()[0] for request in server.requests} == {"HEAD"}
    assert server.exists


def test_bucket_is_deleted_after_a_failed_upload(released_repo, serve):
    server, proxy = serve(), serve()
    settings = [f"{scheme}_PROXY" for scheme in ("HTTP", "HTTPS", "ALL")]
    settings += [name.lower() for name in settings]
    settings += ["AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3"]
    result = run_upload(
        released_repo,
        server.address,
        NO_PROXY="",
        **{name: f"http://{proxy.address}" for name in settings},
    )
    assert result.returncode == 1
    assert "Upload failed" in result.stderr and "***" in result.stderr
    bucket = re.search(r"release-1\.0\.0-[0-9a-f]{16}", result.stdout)[0]
    assert f"PUT /{bucket}" in server.requests
    deleted = [request for request in server.requests if request.startswith("DELETE")]
    assert deleted == [f"DELETE /{bucket}"]
    assert all(urlsplit(r.split()[1]).path.split("/")[1] == bucket for r in server.requests)
    assert not server.exists
    # Another run does not use the same name
    again = run_upload(released_repo, server.address)
    assert "release-1.0.0-" in again.stdout and bucket not in again.stdout
    # Nothing in the environment moves the traffic to another server
    assert proxy.requests == []


def test_bucket_that_cannot_be_deleted_is_named(released_repo, serve):
    result = run_upload(released_repo, serve(undeletable=True).address)
    assert result.returncode == 1
    assert "Upload failed" in result.stderr
    bucket = re.search(r"release-1\.0\.0-\w+", result.stdout)[0]
    assert f"Cannot delete bucket {bucket}," in result.stderr


@pytest.mark.parametrize("target", ["http://192.0.2.1", "https://192.0.2.1"])
def test_redirect_does_not_leave_the_machine(released_repo, serve, target):
    server = serve(redirect=target)
    result = run_upload(released_repo, server.address)
    assert result.returncode == 1
    assert not server.exists
    if os.name == "nt":  # The client there follows redirects
        assert any("192.0.2.1" in request for request in server.requests)


def test_unusable_release_is_refused_before_any_request(release_repo, serve):
    server = serve()

    def refuse(reason):
        result = run_upload(release_repo, server.address)
        assert result.returncode == 1
        assert re.search(reason, result.stderr), result.stderr
        assert server.requests == []

    refuse("Cannot read .*manifest.json")
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    video = release_repo / "data/raw/take_a/cam01.mp4"
    content = video.read_bytes()
    video.write_bytes(content + b"changed")
    refuse("SHA-256 of data/raw/take_a/cam01.mp4 differs")
    video.unlink()
    refuse("Cannot read data/raw/take_a/cam01.mp4")
    video.write_bytes(content)

    path = release_dir(release_repo, "1.0.0") / "recordings.parquet"
    original = pq.read_table(path)
    for uri in ("../cam01.mp4", "C:/cam01.mp4", "/cam01.mp4", "a/..\\..\\cam01.mp4"):
        rows = original.to_pylist()
        rows[0]["uri"] = uri
        pq.write_table(original.from_pylist(rows, schema=original.schema), path)
        refuse("SHA-256 of .*recordings.parquet differs")
        edit_json(
            path.with_name("manifest.json"),
            lambda manifest: manifest["files"][path.name].update(sha256=digest(path)),
        )
        refuse("URI must be relative")
