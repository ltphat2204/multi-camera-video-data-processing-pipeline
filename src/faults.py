import argparse
import csv
import hashlib
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

import av

from src.decoder import decode_frames, timestamp_s
from src.inventory import (
    COLUMNS,
    file_digest,
    load_inventory,
    load_subset,
    verified_videos,
)
from src.smoke import load_config, require_tools

LABEL_COLUMNS = ["take_id", "source_take_id", "camera_id", "fault_type"]
LABEL_COLUMNS += ["level", "start_s", "end_s", "split"]
# Microseconds: fine enough for the smallest drift, 1000 ppm, which is 33 us a frame
TIMESCALE = 1_000_000


def valid_case(case, selection):
    """Say whether a configured case can be applied to every take."""
    if not isinstance(case, dict):
        return False
    kind, level, at = (case.get(key) for key in ("type", "level", "at"))
    if kind == "clean":
        return set(case) == {"type"}
    if not all(case.get("camera") in cameras for cameras in selection.values()):
        return False
    whole = type(level) is int and level > 0
    if kind == "missing_camera":
        return set(case) == {"type", "camera"}
    if kind in ("offset", "drift"):  # a negative offset would not survive in an MP4
        return set(case) == {"type", "camera", "level"} and whole
    if set(case) != {"type", "camera", "level", "at"} or not whole:
        return False
    if kind == "missing_coverage":
        return at in ("start", "end")
    return kind in ("frame_gap", "freeze") and type(at) is float and 0 < at < 1


def load_cases(config_path, selection):
    config = load_config(config_path)
    config = config if isinstance(config, dict) else {}
    threshold_take, cases = config.get("threshold_take"), config.get("cases")
    if threshold_take not in selection or not (isinstance(cases, list) and cases):
        sys.exit(
            f"Invalid config {config_path}: needs a 'threshold_take' from the subset "
            "and a non-empty list of 'cases'"
        )
    for number, case in enumerate(cases, start=1):
        if not valid_case(case, selection):
            sys.exit(f"Invalid config {config_path}: case {number} is invalid: {case}")
    return threshold_take, cases


def read_times(video):
    """Return the presentation time of every frame, then the end of the last one."""
    try:
        times = [timestamp_s(frame) for frame in decode_frames(video)]
    except av.FFmpegError as error:
        sys.exit(f"Cannot decode {video}: {error.strerror}")
    if len(times) < 2 or None in times:
        sys.exit(f"Cannot use {video}: needs at least two frames, all with a PTS")
    step = statistics.median(b - a for a, b in zip(times, times[1:]))
    return times + [times[-1] + step]


def plan_fault(case, times):
    """Return the filter that injects a case's fault, and the interval it affects.

    times holds the start of every frame and the end of the last. The interval is
    [start, end) on the source timeline: the frames that are lost or repeated.
    """
    kind, level, at = (case.get(key) for key in ("type", "level", "at"))
    count = len(times) - 1
    whole = times[0], times[-1]
    if kind == "missing_camera":
        return None, whole
    if kind == "offset":
        return f"setpts=PTS+{level}/1000/TB", whole
    if kind == "drift":
        return f"setpts=PTS*(1+{level}/1000000)", whole

    if kind == "missing_coverage":
        first = 0 if at == "start" else count - level
    else:
        first = round(at * count)
    after = first + level
    # A gap or freeze needs an untouched frame on both sides, a trim on one
    inside = first >= 0 and after <= count if at in ("start", "end") else (
        first >= 1 and after < count
    )
    if not inside or level >= count:
        return None, None
    if kind == "freeze":
        source = f"freezeframes=first={first}:last={after - 1}:replace={first - 1}"
        fault = f"split[a][b];[a][b]{source}"
    else:
        fault = f"select='not(between(n,{first},{after - 1}))'"
    return fault, (times[first], times[after])


def encode(source, target, fault):
    """Re-encode a video with the same settings for every camera, faulty or not."""
    filters = f"settb=1/{TIMESCALE}" + (f",{fault}" if fault else "")
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0"]
    command += ["-vf", filters, "-fps_mode", "passthrough"]
    command += ["-enc_time_base", f"1/{TIMESCALE}", "-c:v", "libx264"]
    command += ["-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
    # The movie timescale holds the start offset, in milliseconds unless set
    command += ["-video_track_timescale", str(TIMESCALE)]
    command += ["-movie_timescale", str(TIMESCALE), str(target)]
    result = subprocess.run(
        command, capture_output=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        reason = result.stderr.strip().rpartition("\n")[2]
        sys.exit(f"FFmpeg cannot write {target}: {reason}")


def refuse_raw(path, source):
    """Exit if a directory to write to is inside the raw data."""
    resolved = Path(os.path.normcase(path.resolve()))
    for raw in (Path("data/raw"), source):
        if resolved.is_relative_to(os.path.normcase(raw.resolve())):
            sys.exit(f"Refusing to write to {path}: it is inside the raw data {raw}")


def refuse_inventory(path):
    """Exit if path holds an inventory that an earlier faults build did not write."""
    if path.exists() and not all(
        re.fullmatch("case_[0-9a-f]{8}", row["take_id"]) for row in load_inventory(path)
    ):
        sys.exit(f"Refusing to overwrite {path}: faults build did not write it")


def write_csv(path, columns, rows):
    with open(path, "w", encoding="utf-8", newline="") as file:
        csv.writer(file, lineterminator="\n").writerows([columns, *rows])
    print(f"{path}: {len(rows)} rows")


def build(config_path, subset_path, output_dir, labels_dir):
    source, selection = load_subset(subset_path)
    for directory in (output_dir, labels_dir):
        refuse_raw(directory, source)
    refuse_inventory(output_dir / "inventory.csv")
    threshold_take, cases = load_cases(config_path, selection)
    require_tools()

    # Verify, read and plan everything first, so that a failure creates nothing
    videos = {
        (take_id, camera_id): video
        for take_id, camera_id, video, _ in verified_videos(
            source, selection, "downscaled/448"
        )
    }
    times = {sample: read_times(video) for sample, video in videos.items()}
    plans = {}
    for take_id, cameras in selection.items():
        for case in cases:
            # A hash, so that neither the name nor the order of cases tells the fault
            spec = repr((take_id, sorted(case.items())))
            name = f"case_{hashlib.sha256(spec.encode()).hexdigest()[:8]}"
            if name in plans:
                sys.exit(f"Invalid config {config_path}: case listed twice: {case}")
            camera = case.get("camera")
            fault, interval = None, ("", "")
            if camera:
                fault, interval = plan_fault(case, times[take_id, camera])
                if interval is None:
                    sys.exit(f"{take_id}/{camera} is too short for {case}")
            plans[name] = take_id, case, fault, interval

    inventory = output_dir / "inventory.csv"
    labels = labels_dir / "labels.csv"
    rows, label_rows = [], []
    try:
        for directory in (output_dir, labels_dir):
            directory.mkdir(parents=True, exist_ok=True)
        # Those of an earlier run would not describe the videos if this one fails
        inventory.unlink(missing_ok=True)
        labels.unlink(missing_ok=True)
        for name, (take_id, case, fault, interval) in sorted(plans.items()):
            (output_dir / name).mkdir(exist_ok=True)
            for camera_id in selection[take_id]:
                faulty = camera_id == case.get("camera")
                target = output_dir / name / f"{camera_id}.mp4"
                encode(videos[take_id, camera_id], target, fault if faulty else None)
                sha256 = file_digest(target, "sha256")
                rows.append([name, camera_id, target.as_posix(), sha256])
                # Listed like the others, so that the inventory does not tell
                if faulty and case["type"] == "missing_camera":
                    target.unlink()
            split = "threshold" if take_id == threshold_take else "evaluation"
            label_rows.append(
                [name, take_id, case.get("camera", ""), case["type"]]
                + [case.get("level", ""), *interval, split]
            )
        write_csv(inventory, COLUMNS, rows)
        write_csv(labels, LABEL_COLUMNS, label_rows)
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="create the videos with known faults")
    command.add_argument("--config", default="configs/faults.yaml")
    command.add_argument("--subset", default="configs/subset.yaml")
    command.add_argument("--output-dir", type=Path, default="data/faults")
    command.add_argument("--labels-dir", type=Path, default="data/fault_labels")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    build(args.config, args.subset, args.output_dir, args.labels_dir)


if __name__ == "__main__":
    main()
