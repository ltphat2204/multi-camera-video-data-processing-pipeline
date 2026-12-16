import argparse
import csv
import json
import sys
from fractions import Fraction
from pathlib import Path

import av

from src.check import load_entries
from src.contact_sheet import ContactSheet, finding_cells
from src.decoder import decode_frames
from src.evaluate import evaluate_visual
from src.freeze import finding, float_or_none
from src.inventory import load_inventory
from src.smoke import load_config
from src.temporal import load_times

SCORES = ["brightness", "black_ratio", "clipped_ratio"]
COLUMNS = ["take_id", "camera_id", "frame_index", "timestamp_s", *SCORES]
THRESHOLDS = ["underexposed_threshold", "overexposed_threshold"]
# Fixed, not tuned: runs of one type closer than this are joined, then short ones dropped
MERGE_GAP_S, MIN_LENGTH_S = Fraction(1, 5), Fraction(1, 10)
# A frame with this share of black or clipped pixels has lost its picture
LOST_RATIO = 0.9


def load_thresholds(config_path):
    config = load_config(config_path)
    config = config if isinstance(config, dict) else {}
    for key in THRESHOLDS:
        value = config.get(key)
        # Outside the gray range a threshold would silently flag nothing or everything
        if type(value) not in (int, float) or not 0 < value < 255:
            sys.exit(
                f"Invalid config {config_path}: '{key}' must be a number "
                "between 0 and 255"
            )
    return config


def score_frame(gray):
    return {
        "brightness": float(gray.mean()),
        "black_ratio": float((gray <= 5).mean()),
        "clipped_ratio": float((gray >= 250).mean()),
    }


def score_sample(uri, count):
    """Decode a sample; return the scores of each frame, and error.

    One frame is held at a time, at its original resolution.
    """
    scores = []
    try:
        for frame in decode_frames(uri):
            scores.append(score_frame(frame.to_ndarray(format="gray")))
    except (av.FFmpegError, IndexError) as error:  # IndexError: no video stream
        return scores, f"PyAV cannot decode {uri}: {error}"
    if len(scores) != count:
        return scores, f"Decoded {len(scores)} of {count} frames in {uri}"
    return scores, None


def group(times, flags):
    """Return the runs of flagged frames as (start, end, positions of their frames).

    Half-open: a frame lasts until the next one, the last frame as long as the one before.
    Frames without a time are passed over.
    """
    timed = [i for i, time in enumerate(times) if time is not None]
    runs = []
    for n, i in enumerate(timed):
        if not flags[i]:
            continue
        start = times[i]
        if n + 1 < len(timed):
            end = times[timed[n + 1]]
        else:
            end = start + (start - times[timed[n - 1]] if n else 0)
        if runs and start - runs[-1][1] < MERGE_GAP_S:
            runs[-1][1] = end
            runs[-1][2].append(i)
        else:
            runs.append([start, end, [i]])
    return [run for run in runs if run[1] - run[0] >= MIN_LENGTH_S]


def interval_findings(camera, kind, times, flags, values, worst, errors=None):
    """Return one finding per run; worst picks its value, errors make it certain."""
    return [
        finding(
            camera,
            kind,
            start,
            end,
            worst(values[i] for i in positions),
            "error" if errors and any(errors[i] for i in positions) else "suspicion",
        )
        for start, end, positions in group(times, flags)
    ]


def exposure_findings(camera, times, scores, thresholds):
    brightness = [score["brightness"] for score in scores]
    low = thresholds["underexposed_threshold"]
    high = thresholds["overexposed_threshold"]
    return interval_findings(
        camera,
        "underexposed",
        times,
        [value < low for value in brightness],
        brightness,
        min,
        [score["black_ratio"] >= LOST_RATIO for score in scores],
    ) + interval_findings(
        camera,
        "overexposed",
        times,
        [value > high for value in brightness],
        brightness,
        max,
        [score["clipped_ratio"] >= LOST_RATIO for score in scores],
    )


def verdict(findings, decode_error):
    """fail, review or pass; None when the sample was not scored completely."""
    if any(found["severity"] == "error" for found in findings):
        return "fail"
    if decode_error:
        return None
    return "review" if findings else "pass"


def build(inventory, output_dir, config):
    thresholds = load_thresholds(config)
    rows = load_inventory(inventory)
    samples = load_times(output_dir / "frames.csv")
    # A sample can be bad in ways a second decode does not show, such as corrupt frames
    bad = load_entries(output_dir / "frames_report.json", dict, "errors")

    takes, table, sheets = {}, [], {}
    for row in rows:
        take_id, camera = row["take_id"], row["camera_id"]
        take = takes.setdefault(
            take_id, {"take_id": take_id, "cameras": [], "findings": []}
        )
        frames = samples.get((take_id, camera), [])
        scores, error = [], "No frames in the frame manifest"
        if frames:
            scores, error = score_sample(row["uri"], len(frames))
        if entry := bad.get((take_id, camera)):
            error = f"{entry.get('reason')}: {entry.get('detail')}"
        table += [
            {"take_id": take_id, "camera_id": camera, "frame_index": index}
            | {"timestamp_s": float_or_none(time)}
            | score
            for (index, time), score in zip(frames, scores)
        ]
        # Frames beyond the manifest have no time, and the reverse have no score
        times = [time for _, time in frames[: len(scores)]]
        found = exposure_findings(camera, times, scores[: len(times)], thresholds)
        summary = {"camera_id": camera, "verdict": verdict(found, error)}
        if error:
            summary["decode_error"] = error
            print(f"{take_id}/{camera}: decode_error: {error}")
        take["cameras"].append(summary)
        take["findings"] += found
        sheet = sheets.setdefault(take_id, ContactSheet())
        sheet.cells += finding_cells(row["uri"], times, found)

    scores_path = output_dir / "visual_scores.csv"
    report_path = output_dir / "visual_report.json"
    try:
        with open(scores_path, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
        report_path.write_text(
            json.dumps({"takes": list(takes.values())}, indent=2, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        # Not the directory of the frames build sheets, which this must not overwrite
        sheet_dir = output_dir / "visual_contact_sheets"
        sheet_dir.mkdir(exist_ok=True)
        for take_id, sheet in sheets.items():
            path = sheet_dir / f"{take_id}.jpg"
            # One finding per row. shortcut: a JPEG side ends at 65,535 pixels, so
            # 315 findings in a take; wrap into more columns if a take gets near that
            if content := sheet.encode(columns=3):
                path.write_bytes(content)
            else:  # One from an earlier run would show findings that are gone
                path.unlink(missing_ok=True)
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")
    errors, incomplete = 0, False
    for take in takes.values():
        incomplete |= any("decode_error" in camera for camera in take["cameras"])
        for found in take["findings"]:
            sample = f"{take['take_id']}/{found['camera_id']}"
            print(f"{sample}: {found['type']} ({found['severity']})")
            errors += found["severity"] == "error"
    print(f"{scores_path}: {len(table)} frames")
    print(f"{report_path}: {len(takes)} takes, {errors} errors")
    if errors or incomplete:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="score the frames of each sample")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command.add_argument("--config", default="configs/visual.yaml")
    command = commands.add_parser("evaluate", help="compare findings with labels")
    command.add_argument("--output-dir", type=Path, default="outputs/visual_faults")
    command.add_argument("--labels-dir", type=Path, default="data/fault_labels/visual")
    # Where visual build wrote the report on the original videos
    command.add_argument("--source-output-dir", type=Path, default="outputs")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "evaluate":
        evaluate_visual(args.output_dir, args.labels_dir, args.source_output_dir)
    else:
        build(args.inventory, args.output_dir, args.config)


if __name__ == "__main__":
    main()
