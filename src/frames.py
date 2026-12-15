import argparse
import csv
import json
import sys
from pathlib import Path

import av

from src.benchmark import benchmark
from src.check import check
from src.decoder import decode_frames
from src.inspection import inspect_video
from src.inventory import find_error, load_inventory
from src.smoke import require_tools

COLUMNS = ["take_id", "camera_id", "uri", "stream_id"]
COLUMNS += ["frame_index", "pts", "time_base", "timestamp_s"]


def read_sample(row):
    """Return a sample's stream metadata, manifest rows and first (reason, detail).

    Metadata is None if the sample could not be probed; the error is None if it is good.
    """
    uri = row["uri"]
    error = find_error(row)
    if error:
        return None, [], error
    try:
        stream = inspect_video(uri)
    except ValueError as error:
        return None, [], ("unreadable", str(error))

    frames, missing_pts, error = [], 0, None
    try:
        for index, frame in enumerate(decode_frames(uri)):
            base = frame.time_base
            time_base = f"{base.numerator}/{base.denominator}"
            if frame.pts is None:
                missing_pts += 1
            timestamp_s = None if frame.pts is None else float(frame.pts * base)
            frames.append(
                [row["take_id"], row["camera_id"], uri, stream["stream_id"]]
                + [index, frame.pts, time_base, timestamp_s]
            )
    except av.FFmpegError as exception:
        detail = f"PyAV cannot decode {uri}: {exception.strerror}"
        error = "decode_error", detail

    declared = stream["declared_frames"]
    # With threads, the decoder can stop early on a truncated file without an error
    if not error and declared and declared != len(frames):
        detail = f"Decoded {len(frames)} of {declared} declared frames in {uri}"
        error = "frame_count_mismatch", detail
    if not error and missing_pts:
        detail = f"{missing_pts} of {len(frames)} frames have no PTS in {uri}"
        error = "missing_pts", detail
    stream = {"take_id": row["take_id"], "camera_id": row["camera_id"], **stream}
    return stream, frames, error


def build(inventory, output_dir):
    require_tools()
    rows = load_inventory(inventory)
    streams, frames, errors = [], [], []
    for row in rows:
        stream, sample_frames, error = read_sample(row)
        if stream:
            streams.append(stream)
        frames += sample_frames
        if error:
            reason, detail = error
            print(f"{row['take_id']}/{row['camera_id']}: {reason}: {detail}")
            errors.append(
                {
                    "take_id": row["take_id"],
                    "camera_id": row["camera_id"],
                    "reason": reason,
                    "detail": detail,
                    "decoded_frames": len(sample_frames),
                }
            )

    valid = len(rows) - len(errors)
    manifest = output_dir / "frames.csv"
    metadata = output_dir / "streams.json"
    report = output_dir / "frames_report.json"
    try:
        with open(manifest, "w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows([COLUMNS, *frames])
        for path, content in (
            (metadata, streams),
            (report, {"valid": valid, "invalid": len(errors), "errors": errors}),
        ):
            path.write_text(
                json.dumps(content, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")
    print(f"{manifest}: {len(frames)} frames")
    print(f"{metadata}: {len(streams)} samples")
    print(f"{report}: {valid} valid, {len(errors)} invalid")
    if errors:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="decode every listed sample")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("check", help="compare the artifacts with FFprobe")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("benchmark", help="compare PyAV with OpenCV")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "check":
        check(args.inventory, args.output_dir, COLUMNS)
        return

    # Before decoding, so that a bad path cannot lose its result
    try:
        args.output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        sys.exit(f"Cannot create {args.output_dir}: {error.strerror}")

    if args.command == "build":
        build(args.inventory, args.output_dir)
    else:
        benchmark(args.inventory, args.output_dir)


if __name__ == "__main__":
    main()
