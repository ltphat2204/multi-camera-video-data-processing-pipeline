import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import sys
from pathlib import PureWindowsPath

import pyarrow as pa
import pyarrow.fs as fs
import pyarrow.parquet as pq

from src.inventory import file_digest
from src.schema import TABLES

KEYS = "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"
CHUNK = 8 * 1024 * 1024
ERRORS = OSError, pa.ArrowException


def loopback_address(endpoint):
    """Return the host and port, or exit when they are not surely on this machine."""
    # Only a literal IP address: what a name resolves to can change after the check
    match = re.fullmatch(r"([0-9.]+|\[[0-9a-fA-F:.]+\]):([0-9]{1,5})", endpoint)
    try:
        if ipaddress.ip_address(match[1].strip("[]")).is_loopback and 0 < int(match[2]) < 65536:
            return match[1], int(match[2])
    except (TypeError, ValueError):
        pass
    # Without the address: it may hold a password
    sys.exit("The endpoint must be a loopback IP address and a port, such as 127.0.0.1:8333")


def connect(host, port, keys):
    # The client follows redirects. With the server as its own proxy, a redirect to
    # another machine comes back here instead of taking the data there.
    proxy = host
    if os.name == "nt":
        # WinHTTP has one proxy per scheme, and PyArrow sets only the first
        proxy = f"{host}:{port};https=http://{host}"
    return fs.S3FileSystem(
        access_key=keys[0],
        secret_key=keys[1],
        endpoint_override=f"{host}:{port}",
        scheme="http",
        region="us-east-1",
        proxy_options={"scheme": "http", "host": proxy, "port": port},
        allow_bucket_creation=True,
        allow_bucket_deletion=True,
        connect_timeout=5,
        request_timeout=60,
    )


def load_release(version, output_dir):
    """Return {object key: (local file, SHA-256)} and a take, once every file matches."""
    release = output_dir / "releases" / version
    path = release / "manifest.json"
    try:
        content = path.read_bytes()
        manifest = json.loads(content)
        if manifest["dataset_version"] != version:
            sys.exit(f"{path} is not of version {version}")
        files = {path.name: (path, hashlib.sha256(content).hexdigest())}
        for name in [*(f"{table}.parquet" for table in TABLES), "data_dictionary.md"]:
            files[name] = release / name, manifest["files"][name]["sha256"]
        files = {f"releases/{version}/{name}": file for name, file in files.items()}
        check_files(files.values())

        path = release / "recordings.parquet"
        rows = pq.read_table(path, columns=["take_id", "uri", "sha256"]).to_pylist()
        videos = {}
        for row in rows:
            uri = row["uri"]
            parts = PureWindowsPath(uri)  # Knows the absolute forms of both systems
            if parts.anchor or ".." in parts.parts:
                sys.exit(f"{path}: URI must be relative and inside the data root: {uri}")
            video = uri, row["sha256"]
            if uri in files or videos.setdefault(uri, video) != video:
                sys.exit(f"{path}: {uri} is also another file")
        take_id = rows[0]["take_id"]
    except (*ERRORS, ValueError, LookupError, TypeError) as error:
        sys.exit(f"Cannot read {path}: {error}")
    check_files(videos.values())
    return files | videos, take_id


def check_files(files):
    for path, sha256 in files:
        try:
            if file_digest(path, "sha256") != sha256:
                sys.exit(f"SHA-256 of {path} differs from the release")
        except OSError as error:
            sys.exit(f"Cannot read {path}: {error.strerror}")


def round_trip(s3, bucket, files, version, take_id):
    """Upload every file, then return what differs when the bucket is read again."""
    for key, (path, _) in files.items():
        with open(path, "rb") as source, s3.open_output_stream(f"{bucket}/{key}") as target:
            shutil.copyfileobj(source, target, CHUNK)
    print(f"Uploaded {len(files)} objects")

    listing = s3.get_file_info(fs.FileSelector(bucket, recursive=True))
    listed = {info.path for info in listing if info.type == fs.FileType.File}
    unexpected = listed ^ {f"{bucket}/{key}" for key in files}
    if unexpected:
        return [f"Missing or unexpected in the listing: {path}" for path in sorted(unexpected)]
    print(f"Listed {len(listed)} objects")

    problems = []
    for key, (_, sha256) in files.items():
        with s3.open_input_stream(f"{bucket}/{key}", buffer_size=CHUNK) as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != sha256:
                problems.append(f"SHA-256 of {key} read from S3 differs from the release")
    if problems:
        return problems
    print(f"Read {len(files)} objects, every SHA-256 matches the release")

    key = f"releases/{version}/frames.parquet"
    query = {"columns": ["frame_index", "timestamp_s"], "filters": [("take_id", "=", take_id)]}
    rows = pq.read_table(f"{bucket}/{key}", filesystem=s3, **query)
    if not rows.equals(pq.read_table(files[key][0], **query)):
        return [f"{key} returned different rows for take {take_id}"]
    print(f"Read two columns of take {take_id}: {len(rows)} rows")
    return []


def upload(version, endpoint, output_dir):
    host, port = loopback_address(endpoint)
    keys = [os.environ.get(name) for name in KEYS]
    if not all(keys):
        sys.exit(f"Set the environment variables {' and '.join(KEYS)}")

    def fail(message):
        for key in sorted(keys, key=len, reverse=True):
            message = message.replace(key, "***")
        sys.exit(message)

    files, take_id = load_release(version, output_dir)
    # PyArrow also accepts a bucket that exists, so nobody else may be able to choose this name
    bucket = f"release-{version}-{secrets.token_hex(8)}"
    try:
        s3 = connect(host, port, keys)
        exists = s3.get_file_info(bucket).type != fs.FileType.NotFound
    except ERRORS as error:
        fail(f"Cannot use the S3 server at {endpoint}: {error}")
    if exists:
        fail(f"Bucket {bucket} already exists: run the command again")
    # Before it exists, so that the name is known even if the process is killed
    print(f"Using bucket {bucket}", flush=True)

    problems = []
    try:
        s3.create_dir(bucket)
        problems += round_trip(s3, bucket, files, version, take_id)
    except ERRORS as error:
        problems.append(f"Upload failed: {error}")
    except KeyboardInterrupt:
        problems.append("Interrupted")
    finally:
        try:
            if s3.get_file_info(bucket).type != fs.FileType.NotFound:
                s3.delete_dir(bucket)
            print(f"Bucket {bucket} is deleted")
        except (*ERRORS, KeyboardInterrupt) as error:
            problems.append(f"Cannot delete bucket {bucket}, delete it yourself: {error!r}")
    if problems:
        fail("\n".join(problems))
