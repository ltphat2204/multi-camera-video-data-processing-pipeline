"""List the samples of a dataset release, one JSON object per line.

An example to copy into another project: it needs only Python 3.12 or later and PyArrow.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path, PureWindowsPath

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA_VERSION = 1
TABLE = "recordings.parquet"
COLUMNS = ["take_id", "camera_id", "uri", "qa_status"]


def read_samples(release, data_root, qa_status=None):
    """Return the samples of a release, or only those with one of these QA statuses.

    The status of a sample without a conclusion is None, which is not a pass.
    Raises OSError or ValueError when the release cannot be trusted or understood.
    """
    path = Path(release) / "manifest.json"
    try:
        manifest = json.loads(path.read_bytes())
        schema_version = manifest["schema_version"]
        if schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"schema_version is {schema_version}, but this reader knows only {SCHEMA_VERSION}"
            )
        of_release = {
            "dataset_version": manifest["dataset_version"],
            "timestamp_convention": manifest["timestamp_convention"],
        }
        expected = manifest["files"][TABLE]["sha256"]
    except (KeyError, TypeError) as error:
        raise ValueError(f"Invalid {path}: missing or malformed field: {error}") from error
    except ValueError as error:
        raise ValueError(f"Cannot use {path}: {error}") from error

    path = Path(release) / TABLE
    content = path.read_bytes()
    found = hashlib.sha256(content).hexdigest()
    if found != expected:
        raise ValueError(f"{path}: SHA-256 is {found}, but the manifest has {expected}")

    samples = []
    for row in pq.read_table(pa.BufferReader(content), columns=COLUMNS).to_pylist():
        if qa_status is not None and row["qa_status"] not in qa_status:
            continue
        uri = PureWindowsPath(row["uri"])  # Knows the absolute forms of both systems
        if uri.anchor or ".." in uri.parts:
            sample = f"{row['take_id']}/{row['camera_id']}"
            raise ValueError(f"{sample}: URI is not inside the data root: {row['uri']}")
        samples.append(row | {"path": str(Path(data_root) / row["uri"])} | of_release)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", help="directory that contains manifest.json")
    parser.add_argument("data_root", help="directory that the URIs start from")
    parser.add_argument(
        "--qa-status",
        nargs="+",
        choices=["pass", "review", "fail"],
        help="only samples with one of these; default: all, also those without a conclusion",
    )
    args = parser.parse_args()
    try:
        samples = read_samples(args.release, args.data_root, args.qa_status)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    for sample in samples:
        print(json.dumps(sample))


if __name__ == "__main__":
    main()
