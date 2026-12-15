import argparse
import csv
import json
import sys
from pathlib import Path

import av

from src.benchmark import benchmark
from src.decoder import decode_frames
from src.inspection import inspect_video
from src.inventory import find_error, load_inventory
from src.smoke import require_tools

COLUMNS = ["take_id", "camera_id", "uri", "stream_id"]
COLUMNS += ["frame_index", "pts", "time_base", "timestamp_s"]


def read_sample(row):
    """Return a sample's stream metadata and manifest rows, or exit if it is bad."""
    uri = row["uri"]
    sample = f"{row['take_id']}/{row['camera_id']}"
    error = find_error(row)
    if error:
        sys.exit(f"{sample}: {': '.join(error)}")

    frames = []
    try:
        stream = inspect_video(uri)
        for index, frame in enumerate(decode_frames(uri)):
            if frame.pts is None:
                sys.exit(f"{sample}: missing_pts: frame {index} of {uri}")
            base = frame.time_base
            time_base = f"{base.numerator}/{base.denominator}"
            timestamp_s = float(frame.pts * base)
            frames.append(
                [row["take_id"], row["camera_id"], uri, stream["stream_id"]]
                + [index, frame.pts, time_base, timestamp_s]
            )
    except av.FFmpegError as error:  # first: some of them are also ValueError
        sys.exit(
            f"{sample}: decode_error: {uri} after {len(frames)} frames: {error.strerror}"
        )
    except ValueError as error:
        sys.exit(f"{sample}: unreadable: {error}")
    # With threads, the decoder can stop early on a truncated file without an error
    declared = stream["declared_frames"]
    if declared is not None and declared != len(frames):
        sys.exit(
            f"{sample}: frame_count_mismatch: decoded {len(frames)} of "
            f"{declared} declared frames in {uri}"
        )
    return {"take_id": row["take_id"], "camera_id": row["camera_id"], **stream}, frames


def build(inventory, output_dir):
    require_tools()
    streams, frames = [], []
    for row in load_inventory(inventory):
        stream, sample_frames = read_sample(row)
        streams.append(stream)
        frames += sample_frames

    manifest, metadata = output_dir / "frames.csv", output_dir / "streams.json"
    try:
        with open(manifest, "w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows([COLUMNS, *frames])
        metadata.write_text(
            json.dumps(streams, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")
    print(f"{manifest}: {len(frames)} frames")
    print(f"{metadata}: {len(streams)} samples")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="decode every listed sample")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command = commands.add_parser("benchmark", help="compare PyAV with OpenCV")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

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
