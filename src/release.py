import argparse
import json
import math
import platform
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from fractions import Fraction
from importlib.metadata import version as library_version
from pathlib import Path, PureWindowsPath

import av
import pyarrow as pa
import pyarrow.parquet as pq

from src import freeze, visual
from src.check import load_entries, load_frames, read_csv
from src.frames import COLUMNS as FRAME_COLUMNS
from src.inventory import file_digest, load_inventory
from src.schema import SCHEMA_VERSION, STREAM, arrow_schema, data_dictionary
from src.smoke import require_tools
from src.storage_benchmark import benchmark
from src.temporal import TIMESYNC_ERRORS, find_timesync

SOURCE = {"name": "Ego-Exo4D", "version": "v2"}
TIMESTAMP_CONVENTION = (
    "Thời điểm trình chiếu (PTS × time_base) tính bằng giây trên trục thời gian "
    "của từng video, không phải thời điểm ghi"
)
TEMPORAL_CONFIG, VISUAL_CONFIG = "configs/temporal.yaml", "configs/visual.yaml"
LIBRARIES = ["av", "numpy", "opencv-python-headless", "pyarrow", "pyyaml"]
# What each stage writes, and which of those files it reads besides inventory and videos
STAGES = [
    (["frames.csv", "streams.json", "frames_report.json"], []),
    (["alignment.csv", "temporal_report.json", "frame_diffs.csv"], ["frames.csv"]),
    (["visual_scores.csv", "visual_report.json"], ["frames.csv", "frames_report.json"]),
]
# Columns shared by the CSV files with one row per frame
FRAME_KEY = ["take_id", "camera_id", "frame_index", "timestamp_s"]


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


def number(cell):
    value = float(cell)
    if not math.isfinite(value):
        raise ValueError(f"{cell} is not a finite number")
    return value


def load_measures(path, columns, optional):
    """Return the parsed rows of each sample; only optional measures may be empty."""

    def parse(row):
        time = row["timestamp_s"]
        measures = {
            column: None if column in optional and not row[column] else number(row[column])
            for column in columns
            if column not in FRAME_KEY
        }
        key = int(row["frame_index"]), number(time) if time else None
        return (row["take_id"], row["camera_id"]), key, measures

    samples = {}
    for sample, key, measures in read_csv(path, columns, parse):
        samples.setdefault(sample, []).append((key, measures))
    return samples


def load_report(path, thresholds):
    """Return the camera entries of a QA report made with these thresholds."""
    cameras = {}
    try:
        report = json.loads(path.read_bytes())
        used = report["thresholds"]
        for take in report["takes"]:
            for camera in take["cameras"]:
                sample = take["take_id"], camera["camera_id"]
                if sample in cameras:
                    raise ValueError(f"duplicate sample {sample}")
                cameras[sample] = camera
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (ValueError, TypeError, KeyError) as error:
        sys.exit(f"Invalid {path}: {error!r}")
    if used != thresholds:
        sys.exit(f"{path} was made with {used}, but the config has {thresholds}")
    return cameras


def parse_frames(path, samples):
    """Return the frame manifest rows of each sample with their values parsed."""
    parsed = {}
    for sample, rows in samples.items():
        parsed[sample] = []
        for position, row in enumerate(rows):
            pts = int(row["pts"]) if row["pts"] else None
            time = float(row["timestamp_s"]) if row["timestamp_s"] else None
            try:
                base = Fraction(row["time_base"])
                expected = None if pts is None else float(pts * base)
            except (ValueError, ArithmeticError) as error:
                sys.exit(f"Invalid {path}: time_base of {'/'.join(sample)}: {error}")
            if int(row["frame_index"]) != position or time != expected:
                sys.exit(f"Invalid {path}: frame {position} of {'/'.join(sample)}")
            parsed[sample].append(
                {"frame_index": position, "pts": pts}
                | {"time_base": row["time_base"], "timestamp_s": time}
            )
    return parsed


def load_tables(rows, output_dir):
    """Return the rows of each table, or exit when the results do not agree."""
    paths = {name: output_dir / name for results, _ in STAGES for name in results}
    raw_frames = load_frames(paths["frames.csv"], FRAME_COLUMNS)
    frames = parse_frames(paths["frames.csv"], raw_frames)
    streams = load_entries(paths["streams.json"], list)
    errors = load_entries(paths["frames_report.json"], dict, "errors")
    differences = load_measures(
        paths["frame_diffs.csv"], freeze.COLUMNS, ["mean_abs_diff"]
    )
    scores = load_measures(
        paths["visual_scores.csv"], visual.COLUMNS, ["sharpness", "occlusion"]
    )
    threshold = {"freeze_threshold": freeze.load_threshold(TEMPORAL_CONFIG)}
    temporal_report = load_report(paths["temporal_report.json"], threshold)
    config = visual.load_thresholds(VISUAL_CONFIG)
    thresholds = {name: config[name] for name in visual.THRESHOLDS}
    visual_report = load_report(paths["visual_report.json"], thresholds)

    samples = {(row["take_id"], row["camera_id"]): row for row in rows}
    for name, found in (
        ("frames.csv", frames),
        ("streams.json", streams),
        ("frames_report.json", errors),
        ("frame_diffs.csv", differences),
        ("visual_scores.csv", scores),
        ("temporal_report.json", temporal_report),
        ("visual_report.json", visual_report),
    ):
        for sample in found:
            if sample not in samples:
                sys.exit(f"{paths[name]}: {'/'.join(map(str, sample))} is not in the inventory")

    fields = {"take_id", "camera_id", *(column.name for column in STREAM)}
    recordings, frame_rows = [], []
    for sample, row in samples.items():
        name = "/".join(sample)
        sample_frames = frames.get(sample, [])
        stream, error = streams.get(sample), errors.get(sample)
        if error is None and not sample_frames:
            sys.exit(f"{name} is in neither {paths['frames.csv']} nor the error report")
        if stream is None and sample_frames:
            sys.exit(f"{name} is not in {paths['streams.json']}")
        if stream is not None and stream.keys() != fields:
            sys.exit(f"Invalid {paths['streams.json']}: wrong fields for {name}")
        if any(
            (frame["uri"], frame["stream_id"]) != (row["uri"], str(stream["stream_id"]))
            for frame in raw_frames.get(sample, [])
        ):
            sys.exit(f"{paths['frames.csv']}: uri or stream_id of {name} does not match")
        # The video is there and matches its checksum, so such an error is from before
        if error and (
            error.get("reason") in ("missing_file", "checksum_mismatch")
            or error.get("decoded_frames") != len(sample_frames)
        ):
            sys.exit(f"{paths['frames_report.json']}: the error of {name} is out of date")
        recordings.append((stream or {}) | row)

        expected = [(frame["frame_index"], frame["timestamp_s"]) for frame in sample_frames]
        measures = [{} for _ in sample_frames]
        for csv_name, table, report_name, report in (
            ("visual_scores.csv", scores, "visual_report.json", visual_report),
            ("frame_diffs.csv", differences, "temporal_report.json", temporal_report),
        ):
            if sample not in report:
                sys.exit(f"{name} is not in {paths[report_name]}")
            measured = table.get(sample, [])
            given = [key for key, _ in measured]
            # A stage that could not read the whole sample says so, and has fewer rows
            partial = "decode_error" in report[sample]
            if given != (expected[: len(given)] if partial else expected):
                sys.exit(f"{paths[csv_name]} does not match the frame manifest in {name}")
            for frame, (_, values) in zip(measures, measured):
                frame |= values
        take = {"take_id": row["take_id"], "camera_id": row["camera_id"]}
        frame_rows += [
            take | frame | values for frame, values in zip(sample_frames, measures)
        ]
    return {"recordings": recordings, "frames": frame_rows}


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
                for path in (TEMPORAL_CONFIG, VISUAL_CONFIG)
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
    command = commands.add_parser("benchmark", help="compare CSV with Parquet on a version")
    command.add_argument("version", help="a version that was built")
    command.add_argument("--output-dir", type=Path, default="outputs")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "build":
        build(args.version, args.inventory, args.output_dir)
    else:
        benchmark(args.version, args.output_dir)


if __name__ == "__main__":
    main()
