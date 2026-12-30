import argparse
import csv
import gzip
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from src.smoke import check_video, load_config, require_tools

COLUMNS = ["take_id", "camera_id", "uri", "sha256"]
# Why find_file_error() rejects a file, whatever it contains
FILE_ERRORS = MISSING_FILE, CHECKSUM_MISMATCH = "missing_file", "checksum_mismatch"


def file_digest(path, algorithm):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, algorithm).hexdigest()


def load_subset(config_path):
    config = load_config(config_path)
    source = config.get("source") if isinstance(config, dict) else None
    takes = config.get("takes") if isinstance(config, dict) else None
    if not (
        isinstance(source, str)
        and source
        and isinstance(takes, dict)
        and takes
        and all(
            isinstance(cameras, list)
            and cameras
            and all(isinstance(camera, str) for camera in cameras)
            for cameras in takes.values()
        )
    ):
        sys.exit(
            f"Invalid config {config_path}: needs a 'source' directory and "
            "'takes' with a non-empty list of cameras each"
        )
    return Path(source), takes


def load_source(source):
    """Read the take metadata and the MD5 of every file the provider published."""
    path = source / "takes.json"
    try:
        takes = {take["take_name"]: take for take in json.loads(path.read_bytes())}
        path = source / ".lab22/manifest.csv.gz"
        with gzip.open(path, "rt", encoding="utf-8") as file:
            next(file)  # format line above the CSV header
            return takes, {row["path"]: row["md5"] for row in csv.DictReader(file)}
    except Exception as error:
        sys.exit(f"Cannot read {path}: {error!r}")


def verified_videos(source, selection):
    """Yield (take, camera, video, digests) once the video matches the source MD5."""
    takes, source_md5 = load_source(source)
    for take_id, cameras in selection.items():
        take = takes.get(take_id)
        if take is None:
            sys.exit(f"Take {take_id} is not in the source metadata")
        for camera_id in cameras:
            sample = f"{take_id}/{camera_id}"
            if cameras.count(camera_id) > 1:
                sys.exit(f"{sample} is selected more than once")
            streams = take["frame_aligned_videos"].get(camera_id)
            if not streams:
                sys.exit(f"{sample} is not in the source metadata")
            if len(streams) > 1:
                sys.exit(f"{sample} has {len(streams)} streams, expected one")
            [stream] = streams.values()
            relative = PurePosixPath(stream["relative_path"])
            path = f"{take['root_dir']}/{relative}"
            if path not in source_md5:
                sys.exit(f"{sample}: {path} is not in the source manifest")
            video = source / path
            try:
                md5, sha256 = (file_digest(video, name) for name in ("md5", "sha256"))
            except OSError as error:
                sys.exit(f"{sample}: cannot read {video.as_posix()}: {error.strerror}")
            if md5 != source_md5[path]:
                sys.exit(
                    f"{sample}: MD5 of {video.as_posix()} differs from the source manifest"
                )
            yield take_id, camera_id, video, sha256


def build(config_path, output):
    source, selection = load_subset(config_path)
    rows = [
        [take_id, camera_id, video.as_posix(), sha256]
        for take_id, camera_id, video, sha256 in verified_videos(source, selection)
    ]

    with open(output, "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerows([COLUMNS, *rows])
    print(f"{output}: {len(rows)} samples")


def load_inventory(path):
    try:
        # utf-8-sig: Excel and PowerShell put a byte order mark in CSV files
        with open(path, encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            columns, rows = reader.fieldnames, list(reader)
    except (OSError, ValueError, csv.Error) as error:
        sys.exit(f"Cannot read inventory {path}: {error}")
    if columns != COLUMNS:
        sys.exit(f"Invalid inventory {path}: columns must be {','.join(COLUMNS)}")
    if not rows:
        sys.exit(f"Invalid inventory {path}: no samples")

    seen = set()
    for line, row in enumerate(rows, start=2):
        if None in row or None in row.values() or not (row["take_id"] and row["camera_id"]):
            sys.exit(f"Invalid inventory {path}: malformed line {line}")
        sample = row["take_id"], row["camera_id"]
        if sample in seen:
            sys.exit(f"Invalid inventory {path}: duplicate sample {'/'.join(sample)}")
        seen.add(sample)
    return rows


def in_data_root(uri):
    """Say whether a URI is relative and stays inside the data root."""
    path = PureWindowsPath(uri)  # Knows the absolute forms of both systems
    return not path.anchor and ".." not in path.parts


def find_file_error(row):
    """Return the (reason, detail) of a lost or changed file, or None.

    Raises OSError when the file cannot be read.
    """
    uri = row["uri"]
    if not Path(uri).is_file():
        return MISSING_FILE, f"Video not found: {uri}"
    sha256 = file_digest(uri, "sha256")
    if sha256 != row["sha256"]:
        return CHECKSUM_MISMATCH, f"SHA-256 of {uri} is {sha256}"
    return None


def find_error(row):
    """Return the first (reason, detail) that makes a sample invalid, or None."""
    try:
        if error := find_file_error(row):
            return error
        check_video(row["uri"])
    except (OSError, ValueError) as error:
        return "unreadable", str(error)
    return None


def check(inventory, output):
    require_tools()
    rows = load_inventory(inventory)

    errors = []
    valid_cameras = {row["take_id"]: 0 for row in rows}
    for row in rows:
        error = find_error(row)
        if error is None:
            valid_cameras[row["take_id"]] += 1
            continue
        reason, detail = error
        print(f"{row['take_id']}/{row['camera_id']}: {reason}: {detail}")
        errors.append(
            {
                "take_id": row["take_id"],
                "camera_id": row["camera_id"],
                "reason": reason,
                "detail": detail,
            }
        )

    short_takes = [take for take, count in valid_cameras.items() if count < 2]
    report = {
        "valid": len(rows) - len(errors),
        "invalid": len(errors),
        "errors": errors,
        "takes_below_two_cameras": short_takes,
    }
    Path(output).write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{output}: {report['valid']} valid, {report['invalid']} invalid")
    if short_takes:
        print(f"Takes with fewer than two valid cameras: {', '.join(short_takes)}")
    if errors or short_takes:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="list the selected samples")
    command.add_argument("--config", required=True)
    command.add_argument("--output", default="data/inventory.csv")
    command = commands.add_parser("check", help="check every listed sample")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output", default="outputs/inventory_report.json")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    # Before the checks, so that a bad path cannot lose their result
    output = Path(args.output)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        sys.exit(f"Cannot create {output.parent}: {error.strerror}")
    if output.is_dir():
        sys.exit(f"Output path is a directory: {output}")

    if args.command == "build":
        build(args.config, args.output)
    else:
        check(args.inventory, args.output)


if __name__ == "__main__":
    main()
