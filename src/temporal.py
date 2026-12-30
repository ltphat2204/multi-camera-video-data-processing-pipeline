import argparse
import csv
import json
import statistics
import sys
from bisect import bisect_left, bisect_right
from collections import namedtuple
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from src import freeze
from src.check import load_frames
from src.evaluate import evaluate
from src.freeze import finding, float_or_none
from src.frames import COLUMNS as FRAME_COLUMNS
from src.inventory import load_inventory

COLUMNS = ["take_id", "reference_camera_id", "reference_frame_index"]
COLUMNS += ["reference_timestamp_s", "camera_id", "frame_index", "timestamp_s"]
COLUMNS += ["delta_s", "capture_delta_s", "status"]
# Of one camera: first and last time, and the mean normal step
Span = namedtuple("Span", "first last step")
# What reading absent or malformed source metadata raises
TIMESYNC_ERRORS = (OSError, ValueError, KeyError, TypeError, StopIteration, csv.Error)


def load_times(path):
    """Return (frame_index, exact time or None) of every frame of each sample."""
    samples = {}
    for sample, rows in load_frames(path, FRAME_COLUMNS).items():
        try:
            samples[sample] = [
                (
                    int(row["frame_index"]),
                    int(row["pts"]) * Fraction(row["time_base"])
                    if row["pts"]
                    else None,
                )
                for row in rows
            ]
        except (ValueError, ZeroDivisionError) as error:
            sys.exit(f"Invalid {path}: time_base of {'/'.join(sample)}: {error}")
    return samples


def match(reference, other, tolerance):
    """Pair each reference frame with at most one frame of the other camera, nearest first.

    Both are lists of (frame_index, time). Returns {position in reference: position in other}.
    """
    order = sorted((time, j) for j, (_, time) in enumerate(other) if time is not None)
    times = [time for time, _ in order]
    candidates = []
    for i, (_, time) in enumerate(reference):
        if time is None:
            continue
        first = bisect_left(times, time - tolerance)
        for near, j in order[first : bisect_right(times, time + tolerance)]:
            candidates.append((abs(near - time), i, j))
    pairs, used = {}, set()
    for _, i, j in sorted(candidates):
        if i not in pairs and j not in used:
            pairs[i] = j
            used.add(j)
    return pairs


def frame_period(steps):
    positive = [step for step in steps if step > 0]
    return statistics.median(positive) if positive else Fraction()


def scan_steps(camera, frames):
    """Return the step findings of one camera and its normal steps, gaps excluded."""
    timed = sorted((time, index) for index, time in frames if time is not None)
    period = frame_period([b - a for (a, _), (b, _) in pairwise(timed)])
    findings, normal = [], []
    for (time, index), (later, next_index) in pairwise(timed):
        step = later - time
        # Frames without PTS in between are not lost
        between = max(next_index - index, 1)
        lost = round(step / period) - between if period else 0
        if not step:
            findings.append(finding(camera, "duplicate_pts", time, later))
        elif lost > 0:
            # From the first lost frame to the next surviving one, end excluded
            start = time + period * between
            findings.append(finding(camera, "frame_gap", start, later, lost))
        elif between == 1:
            normal.append(step)
    return findings, normal


def timing_findings(camera, span, base, tolerance):
    """Compare the span of one camera with that of the take."""
    first, last, step = span
    late, late_end = first - base.first, last - base.last
    if step and base.step:
        ratio = step / base.step - 1
        # The rhythm differs and the ends have moved apart, not only the step size
        accumulated = ratio * (base.last - base.first)
        if min(abs(accumulated), abs(late_end - late)) > tolerance:
            return [finding(camera, "drift", first, last, float(ratio * 10**6))]
    if min(abs(late), abs(late_end)) > tolerance and abs(late_end - late) <= tolerance:
        # Milliseconds, positive when the camera is late
        return [finding(camera, "offset", first, last, float((late + late_end) * 500))]
    findings = []
    if late > tolerance:
        found = finding(camera, "missing_coverage", base.first, first)
        findings.append(found | {"at": "start"})
    if late_end < -tolerance:
        # Like frame gaps, up to where the next frame would have been
        period = base.step or 0
        found = finding(camera, "missing_coverage", last + period, base.last + period)
        findings.append(found | {"at": "end"})
    return findings


def median_known(values):
    known = [value for value in values if value is not None]
    return statistics.median(known) if known else None


def compare_timing(spans, tolerance):
    """Attribute timing faults to the cameras that leave the median of the take."""
    if len(spans) == 2:
        # Either camera may be the wrong one. Each shows the other's short end
        (a, base), (b, span) = spans.items()
        found = timing_findings(b, span, base, tolerance)
        found += [
            other
            for other in timing_findings(a, base, span, tolerance)
            if other["type"] == "missing_coverage"
        ]
        return [other | {"camera_id": None, "cameras": [a, b]} for other in found]
    if len(spans) < 2:
        return []
    base = Span(*map(median_known, zip(*spans.values())))
    return [
        found
        for camera, span in spans.items()
        for found in timing_findings(camera, span, base, tolerance)
    ]


def summarize(deltas):
    if not deltas:
        return None
    return {
        "first": deltas[0],
        "last": deltas[-1],
        "median": statistics.median(deltas),
        "max_abs": max(map(abs, deltas)),
    }


def find_timesync(take_id, uri):
    """Return the paths of takes.json and of the timesync of a take, and its takes.json entry.

    Raises one of TIMESYNC_ERRORS when the source does not describe the take.
    """
    source = next(p for p in Path(uri).parents if (p / "takes.json").is_file())
    takes = json.loads((source / "takes.json").read_bytes())
    take = next(take for take in takes if take["take_name"] == take_id)
    path = source / take["capture"]["root_dir"] / "timesync.csv"
    return source / "takes.json", path, take


def load_timesync(take_id, uri):
    """Return the timesync rows of the take, or [] when the source has none."""
    try:
        _, path, take = find_timesync(take_id, uri)
        with open(path, encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        # Data rows counted from 0, end excluded: no +1 as in the source docs
        return rows[take["timesync_start_idx"] : take["timesync_end_idx"]]
    except TIMESYNC_ERRORS:
        return []


def float_cell(row, column):
    try:
        return float(row[column])
    except (KeyError, TypeError, ValueError):
        return None


def add_capture_delta(rows, report, cameras, timesync):
    """Add capture_delta_s to the alignment rows and camera summaries of one take.

    Only reported: never used to match or to flag.
    """
    reference = report["reference_camera_id"]
    ticks, limits = {}, {}
    for camera, frames in cameras.items():
        column = f"{camera}_global_time"
        if not timesync or column not in timesync[0]:
            limits[camera] = "no_timesync"
        elif not frames:
            continue  # Nothing to compare, so the timesync is not at fault
        elif len(timesync) != len(frames):
            limits[camera] = "row_count_mismatch"
        else:
            ticks[camera] = {
                index: float_cell(row, column)
                for (index, _), row in zip(frames, timesync, strict=True)
            }
            if None in ticks[camera].values():
                limits[camera] = "missing_values"

    # global_time counts ticks: their length comes from the seconds in `<camera>_time`
    known = [
        (seconds, tick)
        for row in timesync
        if (seconds := float_cell(row, f"{reference}_time")) is not None
        and (tick := float_cell(row, f"{reference}_global_time")) is not None
    ]
    seconds_per_tick = None
    if known and known[-1][1] != known[0][1]:
        seconds_per_tick = (known[-1][0] - known[0][0]) / (known[-1][1] - known[0][1])
    elif reference in ticks:
        limits[reference] = "missing_values"

    for row in rows:
        start = ticks.get(reference, {}).get(row["reference_frame_index"])
        end = ticks.get(row["camera_id"], {}).get(row["frame_index"])
        if None not in (start, end, seconds_per_tick):
            row["capture_delta_s"] = (end - start) * seconds_per_tick

    for summary in report["cameras"]:
        camera = summary["camera_id"]
        deltas = [
            row["capture_delta_s"]
            for row in rows
            if row["camera_id"] == camera and row["capture_delta_s"] is not None
        ]
        summary["capture_delta_s"] = summarize(deltas)
        summary["capture_limit"] = limits.get(camera) or limits.get(reference)


FEWER_THAN_TWO_CAMERAS = "fewer_than_two_cameras"


def timing_limit(count):
    """Say what comparing this many cameras with a time cannot tell, or None."""
    if count < 2:
        return FEWER_THAN_TWO_CAMERAS
    return "two_cameras" if count == 2 else None


def compare_take(take_id, cameras):
    """Return the alignment rows and the report of one take.

    cameras maps each camera of the inventory, in its order, to its frames.
    """
    timed = {
        camera: sorted(time for _, time in frames if time is not None)
        for camera, frames in cameras.items()
    }
    reference = next((camera for camera in cameras if timed[camera]), None)
    reference_frames = cameras.get(reference, [])
    steps = [later - time for time, later in pairwise(timed.get(reference, []))]
    tolerance = frame_period(steps) / 2

    others = [camera for camera in cameras if camera != reference]
    pairs = {
        camera: match(reference_frames, cameras[camera], tolerance) for camera in others
    }

    def alignment_row(camera, **cells):
        # A column left out stays empty
        row = dict.fromkeys(COLUMNS) | {"status": "unmatched"}
        row |= {"take_id": take_id, "reference_camera_id": reference}
        return row | {"camera_id": camera} | cells

    rows = []
    for i, (index, time) in enumerate(reference_frames):
        for camera in others:
            cells = {
                "reference_frame_index": index,
                "reference_timestamp_s": float_or_none(time),
            }
            if i in pairs[camera]:
                other_index, other_time = cameras[camera][pairs[camera][i]]
                cells |= {
                    "frame_index": other_index,
                    "timestamp_s": float(other_time),
                    "delta_s": float(other_time - time),
                    "status": "matched",
                }
            rows.append(alignment_row(camera, **cells))
    for camera in others:
        used = set(pairs[camera].values())
        rows += [
            alignment_row(camera, frame_index=index, timestamp_s=float_or_none(time))
            for j, (index, time) in enumerate(cameras[camera])
            if j not in used
        ]

    summaries, findings, spans = [], [], {}
    for camera, frames in cameras.items():
        deltas = []
        if camera == reference:
            # A reference frame counts when any other camera has its counterpart
            matched = len(set().union(*pairs.values()))
        else:
            matched = len(pairs[camera])
            deltas = [
                float(frames[j][1] - reference_frames[i][1])
                for i, j in sorted(pairs[camera].items())
            ]
        times = timed[camera]
        summaries.append(
            {
                "camera_id": camera,
                "frames": len(frames),
                "matched_frames": matched,
                "matched_ratio": matched / len(frames) if frames else 0.0,
                "coverage": {"start_s": float(times[0]), "end_s": float(times[-1])}
                if times
                else None,
                "delta_s": summarize(deltas),
            }
        )
        if not times:
            span = timed.get(reference) or [None]
            findings.append(finding(camera, "missing_camera", span[0], span[-1]))
        found, normal = scan_steps(camera, frames)
        findings += found
        if times:
            step = statistics.mean(normal) if normal else None
            spans[camera] = Span(times[0], times[-1], step)

    findings += compare_timing(spans, tolerance)
    report = {
        "take_id": take_id,
        "reference_camera_id": reference,
        "tolerance_s": float(tolerance),
        "timing_limit": timing_limit(len(spans)),
        "cameras": summaries,
        "findings": findings,
    }
    return rows, report


def build(inventory, output_dir, config):
    threshold = freeze.load_threshold(config)
    takes, uris = {}, {}
    for row in load_inventory(inventory):
        takes.setdefault(row["take_id"], []).append(row["camera_id"])
        uris[row["take_id"], row["camera_id"]] = row["uri"]
    samples = load_times(output_dir / "frames.csv")

    rows, reports, differences = [], [], []
    for take_id, cameras in takes.items():
        take_frames = {camera: samples.get((take_id, camera), []) for camera in cameras}
        take_rows, report = compare_take(take_id, take_frames)
        timesync = load_timesync(take_id, uris[take_id, cameras[0]])
        add_capture_delta(take_rows, report, take_frames, timesync)
        rows += take_rows
        reports.append(report)
        for summary in report["cameras"]:
            camera = summary["camera_id"]
            frames = samples.get((take_id, camera))
            if not frames:
                continue
            found, error = freeze.frame_differences(uris[take_id, camera], len(frames))
            if error:
                summary["decode_error"] = error
                print(f"{take_id}/{camera}: decode_error: {error}")
            differences += [
                [take_id, camera, index, float_or_none(time), difference]
                for (index, time), difference in zip(frames, found)
            ]
            report["findings"] += freeze.freeze_findings(
                camera, frames, found, threshold
            )

    alignment = output_dir / "alignment.csv"
    report_path = output_dir / "temporal_report.json"
    diffs_path = output_dir / "frame_diffs.csv"
    try:
        with open(alignment, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        with open(diffs_path, "w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerows([freeze.COLUMNS, *differences])
        report = {"thresholds": {"freeze_threshold": threshold}, "takes": reports}
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as error:
        sys.exit(f"Cannot write {error.filename}: {error.strerror}")

    errors = 0
    undecoded = any("decode_error" in c for r in reports for c in r["cameras"])
    for report in reports:
        for found in report["findings"]:
            cameras = found["camera_id"] or "+".join(found["cameras"])
            sample = f"{report['take_id']}/{cameras}"
            print(f"{sample}: {found['type']} ({found['severity']})")
            errors += found["severity"] == "error"
    print(f"{alignment}: {len(rows)} rows")
    print(f"{diffs_path}: {len(differences)} frames")
    print(f"{report_path}: {len(reports)} takes, {errors} errors")
    if errors or undecoded:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="match the frames of each take")
    command.add_argument("--inventory", default="data/inventory.csv")
    command.add_argument("--output-dir", type=Path, default="outputs")
    command.add_argument("--config", default="configs/temporal.yaml")
    command = commands.add_parser("evaluate", help="score a report against the labels")
    command.add_argument("--output-dir", type=Path, default="outputs/faults")
    command.add_argument("--labels-dir", type=Path, default="data/fault_labels")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "build":
        build(args.inventory, args.output_dir, args.config)
    else:
        evaluate(args.output_dir, args.labels_dir)


if __name__ == "__main__":
    main()
