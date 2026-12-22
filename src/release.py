import argparse
import json
import math
import platform
import re
import subprocess
import sys
import tempfile
from collections import namedtuple
from datetime import UTC, datetime
from fractions import Fraction
from importlib.metadata import version as library_version
from pathlib import Path, PureWindowsPath

import av
import pyarrow as pa
import pyarrow.parquet as pq

from src import freeze, temporal, visual
from src.check import load_entries, load_frames, read_csv
from src.frames import COLUMNS as FRAME_COLUMNS
from src.inventory import file_digest, load_inventory
from src.release_check import check
from src.schema import SCHEMA_VERSION, STREAM, arrow_schema, data_dictionary
from src.smoke import require_tools
from src.storage_benchmark import benchmark
from src.temporal import TIMESYNC_ERRORS, find_timesync
from src.upload import upload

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
# cameras: the entry of each sample; takes: the entry of each take, its findings parsed
Report = namedtuple("Report", "cameras takes")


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


def load_alignment(path):
    """Return the parsed rows of the alignment table, in file order."""

    def parse(row):
        row = {name: cell or None for name, cell in row.items()}
        for name in ("reference_frame_index", "frame_index"):
            row[name] = None if row[name] is None else int(row[name])
        for name in ("reference_timestamp_s", "timestamp_s", "delta_s", "capture_delta_s"):
            row[name] = None if row[name] is None else number(row[name])
        given = [row["reference_frame_index"] is not None, row["frame_index"] is not None]
        if not any(given) or row["status"] != ("matched" if all(given) else "unmatched"):
            raise ValueError("status does not match the frames")
        if (row["delta_s"] is not None) != all(given):
            raise ValueError("delta_s does not match the status")
        if row["capture_delta_s"] is not None and not all(given):
            raise ValueError("capture_delta_s without a pair")
        return row

    return read_csv(path, temporal.COLUMNS, parse)


def parse_finding(finding, cameras):
    """Return the cameras a finding counts for and its cells in qa_events."""
    camera = finding["camera_id"]
    named = finding["cameras"] if camera is None else [camera]
    if camera is None and (len(named) != 2 or named[0] == named[1]):
        raise ValueError(f"not a pair of cameras: {named}")
    for name in named:
        if name not in cameras:
            raise ValueError(f"unknown camera {name} in a finding")
    cells = {name: finding[name] for name in ("type", "severity", "start_s", "end_s", "value")}
    cells["at"] = finding.get("at")
    start, end = times = finding["start_s"], finding["end_s"]
    if (
        not (cells["type"] and isinstance(cells["type"], str))
        or cells["severity"] not in ("error", "suspicion")
        or cells["at"] not in (None, "start", "end")
        or any(
            type(value) not in (int, float) or not math.isfinite(value)
            for value in (*times, finding["value"])
            if value is not None
        )
        or (start is None) != (end is None)
        or (start is not None and start > end)
    ):
        raise ValueError(f"malformed finding {finding}")
    return named, cells


def load_report(path, thresholds, inventory):
    """Return a QA report made with these thresholds; inventory lists the cameras of each take."""
    cameras, takes = {}, {}
    try:
        report = json.loads(path.read_bytes())
        used = report["thresholds"]
        for take in report["takes"]:
            take_id = take["take_id"]
            if take_id not in inventory or take_id in takes:
                raise ValueError(f"unknown or duplicate take {take_id}")
            findings = [parse_finding(found, inventory[take_id]) for found in take["findings"]]
            takes[take_id] = take | {"findings": findings}
            for camera in take["cameras"]:
                sample = take_id, camera["camera_id"]
                if sample in cameras:
                    raise ValueError(f"duplicate sample {sample}")
                for name in ("decode_error", "texture_error"):
                    # Without its reason, an incomplete step could go unnoticed
                    if name in camera and not (camera[name] and isinstance(camera[name], str)):
                        raise ValueError(f"empty {name} of {sample}")
                cameras[sample] = camera
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        sys.exit(f"Invalid {path}: {error!r}")
    if used != thresholds:
        sys.exit(f"{path} was made with {used}, but the config has {thresholds}")
    return Report(cameras, takes)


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


def check_alignment(paths, alignment, report, takes, frames):
    """Exit unless every frame has its rows, as temporal build writes them."""
    aligned = {}
    for row in alignment:
        aligned.setdefault((row["take_id"], row["camera_id"]), []).append(row)
    for take_id, cameras in takes.items():
        times = {
            camera: [
                (frame["frame_index"], frame["timestamp_s"])
                for frame in frames.get((take_id, camera), [])
            ]
            for camera in cameras
        }
        timed = [
            camera for camera in cameras if any(time is not None for _, time in times[camera])
        ]
        reference = timed[0] if timed else None
        expected = {
            "reference_camera_id": reference,
            "timing_limit": temporal.timing_limit(len(timed)),
        }
        for name, value in expected.items():
            if report.takes[take_id].get(name, "") != value:
                sys.exit(f"{paths['temporal_report.json']}: {name} of {take_id} must be {value}")
        for camera in cameras:
            rows = aligned.get((take_id, camera), [])
            other = camera != reference
            matches = all(row["reference_camera_id"] == reference for row in rows)
            for prefix, wanted in (
                ("reference_", times.get(reference, []) if other else []),
                ("", times[camera] if other else []),
            ):
                index, time = f"{prefix}frame_index", f"{prefix}timestamp_s"
                given = [
                    (row[index], row[time])
                    for row in rows
                    if row[index] is not None or row[time] is not None
                ]
                # The length shows a repeated frame, which the dict would hide
                matches &= len(given) == len(wanted) and dict(given) == dict(wanted)
            if not matches:
                sys.exit(
                    f"{paths['alignment.csv']} does not match the frame manifest "
                    f"in {take_id}/{camera}"
                )


def list_events(takes, errors, temporal_report, visual_report):
    """Return the qa_events rows: by take, then stage, then the order of its report."""
    rows, event_id = [], 0
    for take_id, cameras in takes.items():
        events = [
            ("decode", [camera], {"type": errors[take_id, camera]["reason"], "severity": "error"})
            for camera in cameras
            if (take_id, camera) in errors
        ]
        for stage, report in (("temporal", temporal_report), ("visual", visual_report)):
            events += [(stage, *found) for found in report.takes[take_id]["findings"]]
        for stage, named, cells in events:
            event_id += 1
            rows += [
                {"event_id": event_id, "take_id": take_id, "camera_id": camera, "stage": stage}
                | cells
                for camera in named
            ]
    return rows


def incomplete_steps(timing_limit, timed, scored):
    """Say why the steps did not judge all of a camera, or None when they did.

    timed and scored are its entries in the temporal and visual reports.
    """
    reasons = []
    if timing_limit == "fewer_than_two_cameras":
        reasons.append(
            "Không so được thời gian giữa các camera: "
            "take không đủ hai camera có thời điểm trình chiếu"
        )
    if "decode_error" in timed:
        reasons.append(f"Không tìm được đứng hình trên toàn video: {timed['decode_error']}")
    if "decode_error" in scored:
        reasons.append(f"Không chấm được hình ảnh trên toàn video: {scored['decode_error']}")
    if "texture_error" in scored:
        reasons.append("Không chấm được mờ và che khuất: video không có texture")
    return "; ".join(reasons) or None


def load_tables(rows, output_dir):
    """Return the rows of each table, or exit when the results do not agree."""
    paths = {name: output_dir / name for results, _ in STAGES for name in results}
    takes = {}
    for row in rows:
        takes.setdefault(row["take_id"], []).append(row["camera_id"])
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
    alignment = load_alignment(paths["alignment.csv"])
    threshold = {"freeze_threshold": freeze.load_threshold(TEMPORAL_CONFIG)}
    temporal_report = load_report(paths["temporal_report.json"], threshold, takes)
    config = visual.load_thresholds(VISUAL_CONFIG)
    thresholds = {name: config[name] for name in visual.THRESHOLDS}
    visual_report = load_report(paths["visual_report.json"], thresholds, takes)

    samples = {(row["take_id"], row["camera_id"]): row for row in rows}
    for name, found in (
        ("frames.csv", frames),
        ("streams.json", streams),
        ("frames_report.json", errors),
        ("frame_diffs.csv", differences),
        ("visual_scores.csv", scores),
        ("alignment.csv", [(row["take_id"], row["camera_id"]) for row in alignment]),
        ("temporal_report.json", temporal_report.cameras),
        ("visual_report.json", visual_report.cameras),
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
        if error and not (error.get("reason") and isinstance(error["reason"], str)):
            sys.exit(f"Invalid {paths['frames_report.json']}: no reason for {name}")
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
            ("visual_scores.csv", scores, "visual_report.json", visual_report.cameras),
            ("frame_diffs.csv", differences, "temporal_report.json", temporal_report.cameras),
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

    check_alignment(paths, alignment, temporal_report, takes, frames)
    events = list_events(takes, errors, temporal_report, visual_report)
    found = {sample: [] for sample in samples}
    for event in events:
        found[event["take_id"], event["camera_id"]].append(event)
    for sample, recording in zip(samples, recordings):
        scored = visual_report.cameras[sample]
        seen = [event for event in found[sample] if event["stage"] == "visual"]
        partial = scored.get("decode_error") or scored.get("texture_error")
        # A verdict its findings do not explain means that something is missing
        if scored.get("verdict", "") != visual.verdict(seen, partial):
            sys.exit(f"{paths['visual_report.json']}: wrong verdict for {'/'.join(sample)}")
        limit = temporal_report.takes[sample[0]]["timing_limit"]
        detail = incomplete_steps(limit, temporal_report.cameras[sample], scored)
        recording["qa_status"] = visual.verdict(found[sample], detail)
        recording["qa_detail"] = detail
    return {
        "recordings": recordings,
        "frames": frame_rows,
        "qa_events": events,
        "alignment": alignment,
    }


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
