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
VISUAL_TYPES = ("blur", "underexposed", "overexposed", "occlusion")
# Width of the soft edge of an occluding object, as a fraction of the frame
SOFT_EDGE = 0.05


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


def valid_visual_case(case):
    """Say whether a case is a visual fault that can be applied to any camera."""
    if not isinstance(case, dict):
        return False
    kind, level = case.get("type"), case.get("level")
    if kind == "clean":
        return set(case) == {"type"}
    keys = {"type", "level"} | ({"kernel"} if kind == "blur" else set())
    if kind not in VISUAL_TYPES or set(case) != keys or type(level) is not int:
        return False
    if kind == "blur" and case["kernel"] == "motion":
        # FFmpeg takes odd widths up to 49, and the half-size chroma needs 3
        return 5 <= level <= 49 and level % 2 == 1
    if kind == "blur":
        return case["kernel"] == "gauss" and level > 0
    if kind == "occlusion":
        return 0 < level < 100
    return level < 0 if kind == "underexposed" else level > 0


def load_cases(config_path, selection):
    """Return the threshold take, the (take, case) pairs to build and the config."""
    config = load_config(config_path)
    config = config if isinstance(config, dict) else {}
    threshold_take, cases = config.get("threshold_take"), config.get("cases")
    if threshold_take not in selection or not (isinstance(cases, list) and cases):
        sys.exit(
            f"Invalid config {config_path}: needs a 'threshold_take' from the subset "
            "and a non-empty list of 'cases'"
        )
    every = config.get("every_sample")
    if "every_sample" in config and not (
        isinstance(every, dict)
        and set(every) == {"frames", "at"}
        and type(every["frames"]) is int
        and every["frames"] > 0
        and type(every["at"]) is float
        and 0 < every["at"] < 1
    ):
        sys.exit(f"Invalid config {config_path}: 'every_sample' needs 'frames' and 'at'")
    if not all(
        isinstance(config.get(key, ""), str) for key in ("output_dir", "labels_dir")
    ):
        sys.exit(f"Invalid config {config_path}: directories must be paths")
    for number, case in enumerate(cases, start=1):
        if not (valid_visual_case(case) if every else valid_case(case, selection)):
            sys.exit(f"Invalid config {config_path}: case {number} is invalid: {case}")
    if every:  # one case per camera, which holds that camera only
        planned = [
            (take_id, case | {"camera": camera})
            for take_id, cameras in selection.items()
            for camera in cameras
            for case in cases
        ]
    else:
        planned = [(take_id, case) for take_id in selection for case in cases]
    return threshold_take, planned, config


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


def visual_filter(case, first, last):
    """Return the filters that spoil frames first to last and pass the others as is."""
    kind, level = case["type"], case["level"]
    # All of these work on yuv420p, so the other frames are never converted
    enable = f"enable='between(n,{first},{last})'"
    if kind == "blur" and case["kernel"] == "gauss":
        # Chroma planes are half the size, so half the sigma looks the same
        return ",".join(
            f"gblur=sigma={sigma}:steps=3:planes={planes}:{enable}"
            for sigma, planes in ((level, 1), (level / 2, 6))
        )
    if kind == "blur":  # horizontal motion, again half as wide on chroma
        rows = [
            f"{plane}m='{' '.join('1' * width)}':{plane}rdiv=1/{width}:{plane}mode=row"
            for plane, width in enumerate([level, level // 2 | 1, level // 2 | 1])
        ]
        return f"convolution={':'.join(rows)}:{enable}"
    if kind == "occlusion":  # a dark, defocused object coming in from the left
        alpha = f"clip((W*{level / 100}-X)/(W*{SOFT_EDGE})+0.5,0,1)"
        planes = ":".join(
            f"{plane}='p(X,Y)+({value}-p(X,Y))*{alpha}'"
            for plane, value in (("lum", 32), ("cb", 128), ("cr", 128))
        )
        return f"geq={planes}:{enable}"
    # EV counts linear light, so on the gamma-encoded values the gain is 2^(EV/2.2)
    gain = 2.0 ** (level / 2.2)
    planes = ":".join(
        f"{plane}='clip((val-{zero})*{gain}+{zero},minval,maxval)'"
        for plane, zero in (("y", "minval"), ("u", 128), ("v", 128))
    )
    return f"lutyuv={planes}:{enable}"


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
    if kind in VISUAL_TYPES:
        first = round(at * count)
        after = first + case["frames"]
        if first < 1 or after >= count:
            return None, None
        return visual_filter(case, first, after - 1), (times[first], times[after])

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
    threshold_take, cases, config = load_cases(config_path, selection)
    output_dir = output_dir or Path(config.get("output_dir", "data/faults"))
    labels_dir = labels_dir or Path(config.get("labels_dir", "data/fault_labels"))
    for directory in (output_dir, labels_dir):
        refuse_raw(directory, source)
    refuse_inventory(output_dir / "inventory.csv")
    require_tools()
    every = config.get("every_sample")

    # Verify, read and plan everything first, so that a failure creates nothing
    videos = {
        (take_id, camera_id): video
        for take_id, camera_id, video, _ in verified_videos(source, selection)
    }
    times = {sample: read_times(video) for sample, video in videos.items()}
    plans = {}
    for take_id, case in cases:
        # A hash, so that neither the name nor the order of cases tells the fault
        spec = repr((take_id, sorted(case.items())))
        name = f"case_{hashlib.sha256(spec.encode()).hexdigest()[:8]}"
        if name in plans:
            sys.exit(f"Invalid config {config_path}: case listed twice: {case}")
        camera = case.get("camera")
        fault, interval = None, ("", "")
        if camera and case["type"] != "clean":
            planned = case | (every or {})
            fault, interval = plan_fault(planned, times[take_id, camera])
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
            for camera_id in [case["camera"]] if every else selection[take_id]:
                faulty = camera_id == case.get("camera")
                target = output_dir / name / f"{camera_id}.mp4"
                encode(videos[take_id, camera_id], target, fault if faulty else None)
                sha256 = file_digest(target, "sha256")
                rows.append([name, camera_id, target.as_posix(), sha256])
                # Listed like the others, so that the inventory does not tell
                if faulty and case["type"] == "missing_camera":
                    target.unlink()
            split = "threshold" if take_id == threshold_take else "evaluation"
            # The kernel tells the two kinds of blur apart: gauss2, motion21
            level = f"{case.get('kernel', '')}{case.get('level', '')}"
            label_rows.append(
                [name, take_id, case.get("camera", ""), case["type"]]
                + [level, *interval, split]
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
    # Unset means the directory of the config, else data/faults and data/fault_labels
    command.add_argument("--output-dir", type=Path)
    command.add_argument("--labels-dir", type=Path)
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    build(args.config, args.subset, args.output_dir, args.labels_dir)


if __name__ == "__main__":
    main()
