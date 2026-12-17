import argparse
import csv
import json
import sys
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from src.check import load_entries, read_csv
from src.contact_sheet import ContactSheet, finding_cells
from src.decoder import decode_frames
from src.evaluate import evaluate_visual, score_visual
from src.freeze import finding, float_or_none
from src.inventory import load_inventory
from src.smoke import load_config
from src.temporal import load_times

SCORES = ["brightness", "black_ratio", "clipped_ratio", "sharpness", "occlusion"]
COLUMNS = ["take_id", "camera_id", "frame_index", "timestamp_s", *SCORES]
# Upper end of each threshold: gray levels, a share of the usual sharpness and one of blocks
THRESHOLDS = {
    "underexposed_threshold": 255,
    "overexposed_threshold": 255,
    "blur_threshold": 1,
    "occlusion_threshold": 1,
}
# Columns and rows of the blocks whose texture is compared over time
GRID = (16, 9)
# Fixed, not tuned: runs of one type closer than this are joined, then short ones dropped
MERGE_GAP_S, MIN_LENGTH_S = Fraction(1, 5), Fraction(1, 10)
# A frame with this share of black or clipped pixels has lost its picture
LOST_RATIO = 0.9
# A block below this share of its usual texture has lost it
COVERED_RATIO = 0.1


def load_thresholds(config_path):
    config = load_config(config_path)
    config = config if isinstance(config, dict) else {}
    for key, limit in THRESHOLDS.items():
        value = config.get(key)
        # Outside its range a threshold would silently flag nothing or everything
        if type(value) not in (int, float) or not 0 < value < limit:
            sys.exit(
                f"Invalid config {config_path}: '{key}' must be a number "
                f"between 0 and {limit}"
            )
    return config


def score_frame(gray):
    return {
        "brightness": float(gray.mean()),
        "black_ratio": float((gray <= 5).mean()),
        "clipped_ratio": float((gray >= 250).mean()),
    }


def block_energy(gray):
    """Mean squared Laplacian of each block, over the squared brightness of the frame.

    The division keeps a dark but sharp picture from looking blurred.
    """
    energy = cv2.Laplacian(gray, cv2.CV_32F) ** 2
    return cv2.resize(energy, GRID, interpolation=cv2.INTER_AREA) / max(gray.mean(), 1) ** 2


def relative_energy(blocks):
    """Compare the textured blocks of each frame with their median over the video.

    Return (frames x textured blocks) ratios, None without any texture, and the
    usual energy of those blocks. Flat blocks are mostly noise, so only the more
    textured half counts.
    """
    usual = np.median(blocks, axis=0)
    # shortcut: the median over one video calls a fault that lasts over half of it, or what
    # a moving camera sees, usual; compare with another reference when takes have either
    textured = (usual >= np.median(usual)) & (usual > 0)
    if not textured.any():
        return None, 0.0
    return blocks[:, textured] / usual[textured], float(np.median(usual[textured]))


def score_sample(uri, count):
    """Decode a sample; return the scores of each frame, usual sharpness, and error.

    One frame is held at a time, at its original resolution; only its blocks are kept.
    """
    scores, blocks, error = [], [], None
    try:
        for frame in decode_frames(uri):
            gray = frame.to_ndarray(format="gray")
            scores.append(score_frame(gray))
            blocks.append(block_energy(gray))
    except (av.FFmpegError, IndexError) as failure:  # IndexError: no video stream
        error = f"PyAV cannot decode {uri}: {failure}"
    if not error and len(scores) != count:
        error = f"Decoded {len(scores)} of {count} frames in {uri}"
    if not blocks:
        return scores, None, error
    ratios, usual = relative_energy(np.stack(blocks))
    # Blur lowers every block; a covered part of the picture leaves sharp ones
    sharpness = occlusion = [None] * len(scores)
    if ratios is not None:
        sharpness = np.percentile(ratios, 90, axis=1).tolist()
        occlusion = (ratios < COVERED_RATIO).mean(axis=1).tolist()
    for score, value, covered in zip(scores, sharpness, occlusion):
        score["sharpness"], score["occlusion"] = value, covered
    return scores, usual, error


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


def texture_findings(camera, times, scores, thresholds):
    sharpness = [score["sharpness"] for score in scores]
    occlusion = [score["occlusion"] for score in scores]
    limit = thresholds["blur_threshold"]
    blurred = [value is not None and value < limit for value in sharpness]
    # Blur and overexposure also take texture away, so they are not reported twice
    covered = [
        score["occlusion"] is not None
        and score["occlusion"] > thresholds["occlusion_threshold"]
        and not blur
        and score["brightness"] <= thresholds["overexposed_threshold"]
        for score, blur in zip(scores, blurred)
    ]
    return interval_findings(
        camera, "blur", times, blurred, sharpness, min
    ) + interval_findings(camera, "occlusion", times, covered, occlusion, max)


# Each threshold with its finding type and the decimals of the scores tried as its limits.
# Occlusion is last: it leaves out the frames the blur and overexposure thresholds flag.
# shortcut: values closer than this are not told apart, so that thousands of frames do not
# make thousands of candidates; add a decimal if a best range ever gets that narrow
SUGGESTED = [
    ("underexposed_threshold", "underexposed", "brightness", 0, exposure_findings),
    ("overexposed_threshold", "overexposed", "brightness", 0, exposure_findings),
    ("blur_threshold", "blur", "sharpness", 2, texture_findings),
    ("occlusion_threshold", "occlusion", "occlusion", 4, texture_findings),
]


def load_scores(path):
    """Return the times and the frame scores of each sample of visual_scores.csv."""

    def parse(row):
        # Back to the exact time: rounding must not move a gap across the merge limit
        time = row["timestamp_s"]
        time = Fraction(float(time)).limit_denominator(1_000_000) if time else None
        score = {column: float_or_none(row[column] or None) for column in SCORES}
        return (row["take_id"], row["camera_id"]), time, score

    samples = {}
    for sample, time, score in read_csv(path, COLUMNS, parse):
        times, scores = samples.setdefault(sample, ([], []))
        times.append(time)
        scores.append(score)
    return samples


def suggest_thresholds(path, labels, qr):
    """Return for each threshold the value with the best F1 on the threshold set, or None.

    The value is the middle of the widest range of values that share the best F1. For
    occlusion it is the top of that range, as a person near the camera scores low in it.
    """
    cases = [label for label in labels if label["split"] == "threshold"]
    wanted = {label["take_id"] for label in cases}
    samples = {
        sample: found
        for sample, found in load_scores(path).items()
        if sample[0] in wanted
    }

    def counts(kind, find, thresholds):
        findings = {take_id: [] for take_id in wanted}
        for (take_id, camera), (times, scores) in samples.items():
            findings[take_id] += find(camera, times, scores, thresholds)
        return score_visual(cases, findings, qr)[0]["threshold"][kind]

    # Limits that flag nothing, for the types a candidate is not about
    off = {
        "underexposed_threshold": 0,
        "overexposed_threshold": 255,
        "blur_threshold": 0,
        "occlusion_threshold": 1,
    }
    proposals = {}
    for name, kind, column, decimals, find in SUGGESTED:
        thresholds = dict(off)
        if kind == "occlusion":
            needed = ("blur_threshold", "overexposed_threshold")
            if not all(proposals[other] for other in needed):
                proposals[name] = None
                continue
            thresholds |= {other: proposals[other]["value"] for other in needed}
        observed = {
            round(score[column], decimals)
            for _, scores in samples.values()
            for score in scores
            if score[column] is not None
        }
        upper = THRESHOLDS[name]
        limits = sorted({0, upper} | {value for value in observed if 0 < value < upper})
        # Between two neighbouring scores every value flags the same frames
        best, ranges, joined = 0, [], False
        for low, high in zip(limits, limits[1:]):
            middle = (low + high) / 2
            found = counts(kind, find, thresholds | {name: middle})
            f1 = found["f1"] if found["tp"] else 0
            if f1 > best:
                best, ranges, joined = f1, [], False
            if best and f1 == best:
                if joined:
                    ranges[-1][1] = high
                    ranges[-1][2].append(middle)
                else:
                    ranges.append([low, high, [middle]])
            joined = f1 == best
        proposals[name] = None
        if ranges:
            low, high, tried = max(ranges, key=lambda found: found[1] - found[0])
            middle = tried[-1] if kind == "occlusion" else (low + high) / 2
            value = round(middle, 6)
            found = counts(kind, find, thresholds | {name: value})
            # Scores are not rounded as the limits are, so the middle was never tried
            if not found["tp"] or found["f1"] < best:
                value = round(min(tried, key=lambda t: abs(t - middle)), 6)
                found = counts(kind, find, thresholds | {name: value})
            proposals[name] = {"value": value} | found
    return proposals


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
        scores, usual, error = [], None, "No frames in the frame manifest"
        if frames:
            scores, usual, error = score_sample(row["uri"], len(frames))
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
        timed = scores[: len(times)]
        found = exposure_findings(camera, times, timed, thresholds)
        found += texture_findings(camera, times, timed, thresholds)
        # Scored, but nothing to compare: blur and occlusion stay unknown
        flat = "No texture: blur and occlusion cannot be scored" if usual == 0 else None
        summary = {"camera_id": camera, "verdict": verdict(found, error or flat)}
        if usual is not None:
            summary["usual_sharpness"] = usual
        if error:
            summary["decode_error"] = error
            print(f"{take_id}/{camera}: decode_error: {error}")
        if flat:
            summary["texture_error"] = flat
            print(f"{take_id}/{camera}: texture_error: {flat}")
        take["cameras"].append(summary)
        take["findings"] += found
        sheet = sheets.setdefault(take_id, ContactSheet())
        # A second decode: it can fail where the first one did not
        try:
            cells = finding_cells(row["uri"], times, found)
            failure = "it ended early" if any(cell is None for cell in cells) else None
        except (av.FFmpegError, OSError, IndexError) as raised:
            failure = raised
        if failure:
            summary["sheet_error"] = f"Cannot decode {row['uri']} again: {failure}"
            print(f"{take_id}/{camera}: sheet_error: {summary['sheet_error']}")
        else:
            sheet.cells += cells

    scores_path = output_dir / "visual_scores.csv"
    report_path = output_dir / "visual_report.json"
    try:
        with open(scores_path, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
        used = {name: thresholds[name] for name in THRESHOLDS}
        report = {"thresholds": used, "takes": list(takes.values())}
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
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
        problems = {"decode_error", "texture_error", "sheet_error"}
        incomplete |= any(problems & camera.keys() for camera in take["cameras"])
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
    command.add_argument("--config", default="configs/visual.yaml")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "evaluate":
        config = load_thresholds(args.config)
        evaluate_visual(
            args.output_dir,
            args.labels_dir,
            args.source_output_dir,
            suggest_thresholds,
            {name: config[name] for name in THRESHOLDS},
        )
    else:
        build(args.inventory, args.output_dir, args.config)


if __name__ == "__main__":
    main()
