import argparse
import csv
import json
import sys
from pathlib import Path

import av

from src.benchmark import benchmark
from src.check import check
from src.contact_sheet import ContactSheet
from src.decoder import decode_frames, timestamp_s
from src.inspection import inspect_video
from src.inventory import find_error, load_inventory
from src.smoke import require_tools

COLUMNS = ["take_id", "camera_id", "uri", "stream_id"]
COLUMNS += ["frame_index", "pts", "time_base", "timestamp_s"]


def read_sample(row):
    """Return a sample's stream metadata, frame manifest rows, contact sheet, first error.

    Metadata is None if the sample could not be probed, and the sheet if it gave no frame.
    The error is (reason, detail), or None if the sample is good.
    """
    uri = row["uri"]
    error = find_error(row)
    if error:
        return None, [], None, error
    try:
        stream = inspect_video(uri)
    except ValueError as error:
        return None, [], None, ("unreadable", str(error))

    frames, sheet, corrupt, missing_pts, error = [], ContactSheet(), [], 0, None
    try:
        for index, frame in enumerate(decode_frames(uri)):
            base = frame.time_base
            time_base = f"{base.numerator}/{base.denominator}"
            if frame.is_corrupt:
                corrupt.append(index)
            if frame.pts is None:
                missing_pts += 1
            frames.append(
                [row["take_id"], row["camera_id"], uri, stream["stream_id"]]
                + [index, frame.pts, time_base, timestamp_s(frame)]
            )
            sheet.add(index, frame)
    except av.FFmpegError as exception:
        detail = f"PyAV cannot decode {uri}: {exception.strerror}"
        error = "decode_error", detail

    # The decoder conceals small damage and still returns the frame, without an error
    if not error and corrupt:
        detail = f"{len(corrupt)} of {len(frames)} frames are corrupt in {uri}"
        error = "decode_error", f"{detail}, the first is frame {corrupt[0]}"
    declared = stream["declared_frames"]
    # With threads, the decoder can stop early on a truncated file without an error
    if not error and declared and declared != len(frames):
        detail = f"Decoded {len(frames)} of {declared} declared frames in {uri}"
        error = "frame_count_mismatch", detail
    if not error and missing_pts:
        detail = f"{missing_pts} of {len(frames)} frames have no PTS in {uri}"
        error = "missing_pts", detail
    stream = {"take_id": row["take_id"], "camera_id": row["camera_id"], **stream}
    return stream, frames, sheet.encode(), error


def sheet_name(row):
    return f"{row['take_id']}_{row['camera_id']}.jpg"


def build(inventory, output_dir):
    require_tools()
    rows = load_inventory(inventory)
    samples = {}
    for row in rows:
        sample = f"{row['take_id']}/{row['camera_id']}"
        # Lower case, because Windows file names ignore case
        other = samples.setdefault(sheet_name(row).lower(), sample)
        if other != sample:
            sys.exit(f"{other} and {sample} share the contact sheet {sheet_name(row)}")

    streams, frames, sheets, errors = [], [], {}, []
    for row in rows:
        stream, sample_frames, sheet, error = read_sample(row)
        sheets[sheet_name(row)] = sheet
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

    passed = len(rows) - len(errors)
    frame_manifest = output_dir / "frames.csv"
    metadata = output_dir / "streams.json"
    report = output_dir / "frames_report.json"
    sheet_dir = output_dir / "contact_sheets"
    try:
        with open(frame_manifest, "w", encoding="utf-8", newline="") as file:
            csv.writer(file, lineterminator="\n").writerows([COLUMNS, *frames])
        for path, content in (
            (metadata, streams),
            (report, {"passed": passed, "failed": len(errors), "errors": errors}),
        ):
            path.write_text(
                json.dumps(content, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        sheet_dir.mkdir(exist_ok=True)
        for name, sheet in sheets.items():
            if sheet:
                (sheet_dir / name).write_bytes(sheet)
            else:  # One from an earlier run would show frames that are gone
                (sheet_dir / name).unlink(missing_ok=True)
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")
    print(f"{frame_manifest}: {len(frames)} frames")
    print(f"{metadata}: {len(streams)} samples")
    print(f"{report}: {passed} passed, {len(errors)} failed")
    print(f"{sheet_dir}: {sum(map(bool, sheets.values()))} contact sheets")
    if errors:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("build", "decode every listed sample"),
        ("check", "compare the artifacts with FFprobe"),
        ("benchmark", "compare PyAV with OpenCV"),
    ):
        command = commands.add_parser(name, help=help_text)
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
