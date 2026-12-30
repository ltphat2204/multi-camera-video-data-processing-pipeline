import argparse
import json
import platform
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from importlib.metadata import version as library_version
from pathlib import Path

import av
import pyarrow as pa
import pyarrow.parquet as pq

from src.inventory import file_digest, find_file_error, in_data_root, load_inventory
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


def committed_head(configs):
    """Return the current commit, or exit when it is not the code and these configs in use."""
    paths = ["src", "configs", *configs]
    changes = git("status", "--porcelain", "--untracked-files=all", "--", *paths)
    if changes:
        sys.exit(f"Commit the changes in src and configs first:\n{changes}")
    git("ls-files", "--error-unmatch", "--", *configs)  # status says nothing of ignored files
    return git("rev-parse", "HEAD")


def new_release(version, output_dir):
    """Return the directory of a version, or exit when it is malformed or exists."""
    if not re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", version):
        sys.exit(f"Invalid version {version!r}: must be MAJOR.MINOR.PATCH")
    release = output_dir / "releases" / version
    if release.exists():
        sys.exit(f"{release} already exists: a released version never changes")
    return release


def check_uris(rows):
    for row in rows:
        if not in_data_root(row["uri"]):
            sys.exit(
                f"{row['take_id']}/{row['camera_id']}: "
                f"URI must be relative and inside the data root: {row['uri']}"
            )


def find_excluded(rows):
    """Return {sample: (reason, detail)} of the videos that are lost or changed."""
    excluded = {}
    for row in rows:
        sample, uri = f"{row['take_id']}/{row['camera_id']}", row["uri"]
        try:
            error = find_file_error(row)
        except OSError as error:
            sys.exit(f"{sample}: cannot read {uri}: {error.strerror}")
        if error:
            excluded[row["take_id"], row["camera_id"]] = error
    return excluded


def check_order(inventory, rows, output_dir):
    """Exit when a result is missing or older than a file its stage read."""
    videos = [Path(row["uri"]) for row in rows]
    source = [Path(inventory), *(video for video in videos if video.is_file())]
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


def tool_versions(tools):
    """Return the versions of everything that makes the results; tools is of require_tools()."""
    return (
        {"python": platform.python_version()}
        | {name: library_version(name) for name in LIBRARIES}
        | {"av_ffmpeg": av.ffmpeg_version_info}
        | tools
    )


def build(version, inventory, output_dir, subset, pipeline_config, expected_commit):
    release = new_release(version, output_dir)
    if not (subset or pipeline_config):
        subset = SUBSET_CONFIG
    configs = [subset, TEMPORAL_CONFIG, VISUAL_CONFIG, pipeline_config]
    configs = [Path(path).as_posix() for path in configs if path]
    commit = committed_head(configs)
    if expected_commit and commit != expected_commit:
        sys.exit(f"The commit is {commit}, but the results were made with {expected_commit}")
    tools = require_tools()
    rows = load_inventory(inventory)
    check_uris(rows)
    excluded = find_excluded(rows)
    if len(excluded) == len(rows):
        sys.exit(f"Nothing to release: every sample is excluded, all {len(rows)} lost or changed")
    check_order(inventory, rows, output_dir)
    tables = {}
    for name, table_rows in load_tables(rows, output_dir, excluded).items():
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
            "configs": {path: file_digest(path, "sha256") for path in configs},
            "inputs": {"inventory.csv": file_digest(inventory, "sha256")}
            | {path.name: file_digest(path, "sha256") for path in results},
            "versions": tool_versions(tools),
            "excluded": [
                {"take_id": take_id, "camera_id": camera_id, "reason": reason}
                for (take_id, camera_id), (reason, _) in excluded.items()
            ],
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
    for sample, (reason, detail) in excluded.items():
        print(f"{'/'.join(sample)}: excluded: {reason}: {detail}")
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
    command.add_argument(
        "--subset-config",
        help=f"selection of the samples (default: {SUBSET_CONFIG}, none with --pipeline-config)",
    )
    command.add_argument("--pipeline-config", help="config of the pipeline that runs this")
    command.add_argument("--expected-commit", help="refuse to package at another commit")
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
        build(
            args.version,
            args.inventory,
            args.output_dir,
            args.subset_config,
            args.pipeline_config,
            args.expected_commit,
        )
    elif args.command == "upload":
        upload(args.version, args.endpoint, args.output_dir)
    elif args.command == "check":
        check(args.version, args.output_dir)
    else:
        benchmark(args.version, args.output_dir)


if __name__ == "__main__":
    main()
