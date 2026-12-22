import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from importlib.metadata import version as library_version
from pathlib import Path, PureWindowsPath

import av
import pyarrow as pa
import pyarrow.parquet as pq

from src.inventory import file_digest, load_inventory
from src.release_check import check
from src.release_tables import STAGES, TEMPORAL_CONFIG, VISUAL_CONFIG, load_tables
from src.schema import SCHEMA_VERSION, arrow_schema, data_dictionary
from src.smoke import require_tools
from src.storage_benchmark import benchmark
from src.temporal import TIMESYNC_ERRORS, find_timesync
from src.upload import upload

SOURCE = {"name": "Ego-Exo4D", "version": "v2"}
TIMESTAMP_CONVENTION = (
    "Thời điểm trình chiếu (PTS × time_base) tính bằng giây trên trục thời gian "
    "của từng video, không phải thời điểm ghi"
)
# The selection of samples; the other configs hold the thresholds of the reports
SUBSET_CONFIG = "configs/subset.yaml"
LIBRARIES = ["av", "numpy", "opencv-python-headless", "pyarrow", "pyyaml"]


def git(*command):
    try:
        result = subprocess.run(
            ["git", *command], capture_output=True, encoding="utf-8", errors="replace"
        )
    except OSError as error:
        sys.exit(f"Cannot run git: {error}")
    if result.returncode:
        sys.exit(f"git {command[0]} failed: {result.stderr.strip()}")
    return result.stdout.rstrip()


def committed_head():
    """Return the current commit, or exit when it is not the code and config in use."""
    changes = git("status", "--porcelain", "--untracked-files=all", "--", "src", "configs")
    if changes:
        sys.exit(f"Commit the changes in src and configs first:\n{changes}")
    return git("rev-parse", "HEAD")


def check_videos(rows):
    for row in rows:
        sample, uri = f"{row['take_id']}/{row['camera_id']}", row["uri"]
        path = PureWindowsPath(uri)  # Knows the absolute forms of both systems
        if path.anchor or ".." in path.parts:
            sys.exit(f"{sample}: URI must be relative and inside the data root: {uri}")
        try:
            sha256 = file_digest(uri, "sha256")
        except OSError as error:
            sys.exit(f"{sample}: cannot read {uri}: {error.strerror}")
        if sha256 != row["sha256"]:
            sys.exit(f"{sample}: SHA-256 of {uri} differs from the inventory")


def check_order(inventory, rows, output_dir):
    """Exit when a result is missing or older than a file its stage read."""
    source = [Path(inventory), *(Path(row["uri"]) for row in rows)]
    timesync = []
    # The first camera of each take, as temporal build does
    for take_id, uri in {row["take_id"]: row["uri"] for row in reversed(rows)}.items():
        try:
            metadata, path, _ = find_timesync(take_id, uri)
            timesync += [metadata, path] if path.is_file() else [metadata]
        except TIMESYNC_ERRORS:
            pass  # temporal build goes on without it too
    try:
        for results, read in STAGES:
            inputs = source + [output_dir / name for name in read]
            if "alignment.csv" in results:
                inputs += timesync
            newest = max(inputs, key=lambda path: path.stat().st_mtime_ns)
            for name in results:
                path = output_dir / name
                if path.stat().st_mtime_ns < newest.stat().st_mtime_ns:
                    sys.exit(f"{path} is older than {newest}: run its stage again")
    except OSError as error:
        sys.exit(f"Cannot read {error.filename}: {error.strerror}")


def describe(path):
    return {"bytes": path.stat().st_size, "sha256": file_digest(path, "sha256")}


def build(version, inventory, output_dir):
    if not re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", version):
        sys.exit(f"Invalid version {version!r}: must be MAJOR.MINOR.PATCH")
    release = output_dir / "releases" / version
    if release.exists():
        sys.exit(f"{release} already exists: a released version never changes")
    commit = committed_head()
    tools = require_tools()
    rows = load_inventory(inventory)
    check_videos(rows)
    check_order(inventory, rows, output_dir)
    tables = {}
    for name, table_rows in load_tables(rows, output_dir).items():
        try:
            tables[name] = pa.Table.from_pylist(table_rows, arrow_schema(name))
        except (ValueError, TypeError, OverflowError) as error:
            sys.exit(f"Invalid values for the {name} table in {output_dir}: {error}")

    results = [output_dir / name for names, _ in STAGES for name in names]
    try:
        manifest = {
            "dataset_version": version,
            "schema_version": SCHEMA_VERSION,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "git_commit": commit,
            "source": SOURCE,
            "timestamp_convention": TIMESTAMP_CONVENTION,
            "configs": {
                path: file_digest(path, "sha256")
                for path in (SUBSET_CONFIG, TEMPORAL_CONFIG, VISUAL_CONFIG)
            },
            "inputs": {"inventory.csv": file_digest(inventory, "sha256")}
            | {path.name: file_digest(path, "sha256") for path in results},
            "versions": {"python": platform.python_version()}
            | {name: library_version(name) for name in LIBRARIES}
            | {"av_ffmpeg": av.ffmpeg_version_info}
            | tools,
            "files": {},
        }
        release.parent.mkdir(exist_ok=True)
        # On the same disk, so that the rename makes the whole version appear at once
        with tempfile.TemporaryDirectory(prefix=".tmp-", dir=release.parent) as directory:
            staging = Path(directory) / version
            staging.mkdir()
            for name, table in tables.items():
                path = staging / f"{name}.parquet"
                pq.write_table(table, path, compression="zstd")
                manifest["files"][path.name] = {"rows": len(table)} | describe(path)
            path = staging / "data_dictionary.md"
            path.write_text(data_dictionary(), encoding="utf-8", newline="\n")
            manifest["files"][path.name] = describe(path)
            (staging / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            staging.rename(release)
    except OSError as error:
        sys.exit(f"Cannot build {release}: {error}")
    for name, table in tables.items():
        print(f"{release / name}.parquet: {len(table)} rows")
    print(f"{release}: version {version}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="package the results as a new version")
    command.add_argument("version", help="MAJOR.MINOR.PATCH")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("check", help="check that a version is intact")
    command.add_argument("version", help="a version that was built")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("benchmark", help="compare CSV with Parquet on a version")
    command.add_argument("version", help="a version that was built")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("upload", help="test a version on a local S3 server")
    command.add_argument("version", help="a version that was built")
    command.add_argument("--endpoint", required=True, help="such as 127.0.0.1:8333")
    command.add_argument("--output-dir", type=Path, default="outputs")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "build":
        build(args.version, args.inventory, args.output_dir)
    elif args.command == "upload":
        upload(args.version, args.endpoint, args.output_dir)
    elif args.command == "check":
        check(args.version, args.output_dir)
    else:
        benchmark(args.version, args.output_dir)


if __name__ == "__main__":
    main()
