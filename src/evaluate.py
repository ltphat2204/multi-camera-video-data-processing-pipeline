import csv
import json
import sys
from bisect import bisect_right

from src import freeze
from src.faults import LABEL_COLUMNS

TYPES = ["missing_camera", "frame_gap", "freeze", "offset", "drift"]
TYPES += ["missing_coverage", "duplicate_pts"]  # no case injects the last one
SPLITS = ["threshold", "evaluation"]
TIMED = ("frame_gap", "freeze")  # these must also overlap the labelled interval
ESTIMATED = ("offset", "drift")


def read_csv(path, columns, parse):
    """Return parse(row) of every row of a CSV with exactly these columns."""
    try:
        with open(path, encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != columns:
                sys.exit(f"Invalid {path}: columns must be {','.join(columns)}")
            rows = []
            for row in reader:
                try:
                    if None in row or None in row.values():
                        raise ValueError("wrong number of cells")
                    rows.append(parse(row))
                except ValueError as error:
                    sys.exit(f"Invalid {path}: line {reader.line_num}: {error}")
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (UnicodeDecodeError, csv.Error) as error:
        sys.exit(f"Cannot read {path}: {error}")
    return rows


def parse_label(row):
    kind = row["fault_type"]
    if kind != "clean" and (kind not in TYPES or not row["camera_id"]):
        raise ValueError("needs a known fault_type and, unless clean, a camera_id")
    if row["split"] not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}")
    if kind in TIMED:
        row["start_s"], row["end_s"] = float(row["start_s"]), float(row["end_s"])
    if kind in ESTIMATED:
        row["level"] = int(row["level"])
    return row


def load_report(path):
    """Return the findings and the decode errors of each take of a temporal report."""
    findings, decode_errors = {}, []
    try:
        for take in json.loads(path.read_bytes())["takes"]:
            take_id = take["take_id"]
            if take_id in findings:
                raise ValueError(f"take {take_id} is listed twice")
            for finding in take["findings"]:
                kind = finding["type"]
                if kind not in TYPES:
                    raise ValueError(f"unknown finding type {kind!r}")
                finding["camera_id"]  # null when only two cameras are left
                if kind in TIMED:
                    float(finding["start_s"]), float(finding["end_s"])
                if kind in ESTIMATED:
                    float(finding["value"])
            findings[take_id] = take["findings"]
            decode_errors += [
                f"{take_id}/{camera['camera_id']}"
                for camera in take["cameras"]
                if "decode_error" in camera
            ]
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (ValueError, TypeError, KeyError) as error:
        sys.exit(f"Invalid {path}: {error!r}")
    return findings, decode_errors


def overlap(label, finding):
    """Intersection over union of the two intervals."""
    start, end = float(finding["start_s"]), float(finding["end_s"])
    both = min(end, label["end_s"]) - max(start, label["start_s"])
    either = max(end, label["end_s"]) - min(start, label["start_s"])
    return max(both, 0) / either if either > 0 else 0


def correct(label, finding):
    """Right type, right camera and, for timed faults, enough overlap."""
    return (
        finding["type"] == label["fault_type"]
        # A finding between two cameras names none, so it is never right
        and finding["camera_id"] == label["camera_id"]
        # The margin absorbs float and timescale rounding at exactly one half
        and (finding["type"] not in TIMED or overlap(label, finding) >= 0.5 - 1e-4)
    )


def rates(tp, fp, fn):
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


def score(labels, findings):
    """Return the counts per split and type, and the error of each estimate."""
    counts = {split: {kind: [0, 0, 0] for kind in TYPES} for split in SPLITS}
    estimates = []
    for label in labels:
        split, fault = label["split"], label["fault_type"]
        entries = findings[label["take_id"]]
        hit = next((entry for entry in entries if correct(label, entry)), None)
        for entry in entries:
            if entry is not hit:
                counts[split][entry["type"]][1] += 1
        if fault == "clean":
            continue
        counts[split][fault][0 if hit else 2] += 1
        if hit and fault in ESTIMATED:
            estimates.append(
                {
                    "take_id": label["take_id"],
                    "camera_id": label["camera_id"],
                    "type": fault,
                    "split": split,
                    "injected": label["level"],
                    "estimated": float(hit["value"]),
                    "error": float(hit["value"]) - label["level"],
                }
            )
    splits = {
        split: {kind: rates(*count) for kind, count in kinds.items()}
        for split, kinds in counts.items()
    }
    return splits, estimates


def load_differences(path):
    """Return the frames and the differences of each sample of frame_diffs.csv."""

    def parse(row):
        time, difference = (
            float(row[column]) if row[column] else None
            for column in ("timestamp_s", "mean_abs_diff")
        )
        sample = row["take_id"], row["camera_id"]
        return sample, (int(row["frame_index"]), time), difference

    samples = {}
    for sample, frame, difference in read_csv(path, freeze.COLUMNS, parse):
        frames, differences = samples.setdefault(sample, ([], []))
        frames.append(frame)
        differences.append(difference)
    return samples


def suggest_threshold(labels, samples):
    """Return the freeze threshold with the best F1 on the threshold set, or None."""
    cases = [label for label in labels if label["split"] == "threshold"]
    wanted = {label["take_id"] for label in cases}
    samples = {
        sample: found for sample, found in samples.items() if sample[0] in wanted
    }
    observed = sorted(
        {d for _, differences in samples.values() for d in differences if d is not None}
    )
    # Only a labelled repeat can add a hit, so the candidates sit just above theirs
    repeats = set()
    for label in cases:
        if label["fault_type"] != "freeze":
            continue
        sample = label["take_id"], label["camera_id"]
        for (_, time), difference in zip(*samples.get(sample, ([], []))):
            if time is None or difference is None:
                continue
            # The labels are on the source timeline, rounded to the video's timescale
            if label["start_s"] - 1e-4 <= time < label["end_s"] - 1e-4:
                repeats.add(difference)

    best = None
    for repeat in sorted(repeats):
        above = bisect_right(observed, repeat)
        # Halfway to the next observed difference, so that it takes this one in
        value = (repeat + observed[above]) / 2 if above < len(observed) else repeat + 1
        value = round(value, 6)  # far finer than the steps between differences
        findings = {take_id: [] for take_id in wanted}
        for (take_id, camera), (frames, differences) in samples.items():
            findings[take_id] += freeze.freeze_findings(
                camera, frames, differences, value
            )
        counts = score(cases, findings)[0]["threshold"]["freeze"]
        f1 = 2 * counts["tp"] / (2 * counts["tp"] + counts["fp"] + counts["fn"] or 1)
        # On a tie the higher one, which leaves more room for noisy repeats
        if counts["tp"] and (best is None or f1 >= best["f1"]):
            best = {"value": value} | counts | {"f1": f1}
    return best


def evaluate(output_dir, labels_dir):
    labels_path = labels_dir / "labels.csv"
    report_path = output_dir / "temporal_report.json"
    labels = read_csv(labels_path, LABEL_COLUMNS, parse_label)
    findings, decode_errors = load_report(report_path)
    samples = load_differences(output_dir / "frame_diffs.csv")

    cases = [label["take_id"] for label in labels]
    if len(set(cases)) != len(cases):
        sys.exit(f"Invalid {labels_path}: a case is listed twice")
    differing = sorted(set(cases) ^ set(findings))
    if differing:
        sys.exit(
            f"{labels_path} and {report_path} do not list the same cases, "
            f"such as {differing[0]}"
        )

    splits, estimates = score(labels, findings)
    proposal = suggest_threshold(labels, samples)
    result = {
        "freeze_threshold": proposal,
        "splits": splits,
        "estimates": estimates,
        "decode_errors": decode_errors,
    }
    path = output_dir / "temporal_evaluation.json"
    try:
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        sys.exit(f"Cannot write {path}: {error.strerror}")

    for sample in decode_errors:
        print(f"{sample}: decode_error: evaluated on what could be decoded")
    if proposal:
        # Fixed point: YAML would read an exponent such as 4e-05 as text
        print(f"suggested freeze_threshold: {proposal['value']:.6f}")
    else:
        print("suggested freeze_threshold: none, no labelled freeze can be detected")
    print(f"{path}: {len(labels)} cases")
