import json
import sys
from bisect import bisect_right

from src import freeze
from src.check import read_csv
from src.faults import LABEL_COLUMNS, VISUAL_TYPES

TYPES = ["missing_camera", "frame_gap", "freeze", "offset", "drift"]
TYPES += ["missing_coverage", "duplicate_pts"]  # no case injects the last one
SPLITS = ["threshold", "evaluation"]
TIMED = ("frame_gap", "freeze")  # these must also overlap the labelled interval
ESTIMATED = ("offset", "drift")
# Absorbs float and timescale rounding where a value sits exactly on a limit
ROUNDING = 1e-4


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


def load_report(path, types=TYPES, timed=TIMED):
    """Return the findings of each take of a QA report, its samples and decode errors."""
    findings, samples, decode_errors = {}, set(), []
    try:
        for take in json.loads(path.read_bytes())["takes"]:
            take_id = take["take_id"]
            if take_id in findings:
                raise ValueError(f"take {take_id} is listed twice")
            for finding in take["findings"]:
                kind = finding["type"]
                if kind not in types:
                    raise ValueError(f"unknown finding type {kind!r}")
                finding["camera_id"]  # null when only two cameras are left
                if kind in timed:
                    float(finding["start_s"]), float(finding["end_s"])
                if kind in ESTIMATED:
                    float(finding["value"])
            findings[take_id] = take["findings"]
            samples |= {(take_id, camera["camera_id"]) for camera in take["cameras"]}
            decode_errors += [
                f"{take_id}/{camera['camera_id']}"
                for camera in take["cameras"]
                if "decode_error" in camera
            ]
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (ValueError, TypeError, KeyError) as error:
        sys.exit(f"Invalid {path}: {error!r}")
    return findings, samples, decode_errors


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
        and (finding["type"] not in TIMED or overlap(label, finding) >= 0.5 - ROUNDING)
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
            if label["start_s"] - ROUNDING <= time < label["end_s"] - ROUNDING:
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


def refuse_stale(paths, rerun="frames build and temporal build"):
    """Exit if a file of the chain is newer than the one made from it."""
    try:
        times = [path.stat().st_mtime_ns for path in paths]
    except OSError as error:
        sys.exit(f"Cannot read {error.filename}: {error.strerror}")
    for i in range(1, len(paths)):
        if times[i - 1] > times[i]:
            sys.exit(
                f"{paths[i]} is older than {paths[i - 1]}: run {rerun} again"
            )


def check_cases(labels, findings, labels_path, report_path):
    """Exit unless the labels and the report list the same cases, each once."""
    cases = [label["take_id"] for label in labels]
    if len(set(cases)) != len(cases):
        sys.exit(f"Invalid {labels_path}: a case is listed twice")
    differing = sorted(set(cases) ^ set(findings))
    if differing:
        sys.exit(
            f"{labels_path} and {report_path} do not list the same cases, "
            f"such as {differing[0]}"
        )


def evaluate(output_dir, labels_dir):
    labels_path = labels_dir / "labels.csv"
    report_path = output_dir / "temporal_report.json"
    labels = read_csv(labels_path, LABEL_COLUMNS, parse_label)
    findings, _, decode_errors = load_report(report_path)
    samples = load_differences(output_dir / "frame_diffs.csv")

    check_cases(labels, findings, labels_path, report_path)
    refuse_stale([labels_path, output_dir / "frames.csv", report_path])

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


QR_COLUMNS = ["take_id", "camera_id", "start_s", "end_s"]


def parse_visual_label(row):
    kind = row["fault_type"]
    if kind not in (*VISUAL_TYPES, "clean") or not row["camera_id"]:
        raise ValueError("needs a known fault_type and a camera_id")
    if row["split"] not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}")
    if kind != "clean":
        if not row["level"]:
            raise ValueError("needs a level")
        row["start_s"], row["end_s"] = float(row["start_s"]), float(row["end_s"])
    return row


def parse_qr_label(row):
    """A segment of a source video where a QR phone occludes the camera."""
    row["start_s"], row["end_s"] = float(row["start_s"]), float(row["end_s"])
    if not row["start_s"] < row["end_s"]:
        raise ValueError("start_s must be before end_s")
    return row | {"fault_type": "occlusion"}


def matches_label(label, finding):
    """Right type, right camera and enough overlap."""
    return (
        finding["type"] == label["fault_type"]
        and finding["camera_id"] == label["camera_id"]
        and overlap(label, finding) >= 0.5 - ROUNDING
    )


def match(labels, findings):
    """Give each label at most one finding; return the labels hit and the rest found."""
    hits, rest = [], list(findings)
    for label in labels:
        hit = next((entry for entry in rest if matches_label(label, entry)), None)
        if hit:
            hits.append(label)
            rest.remove(hit)
    return hits, rest


def with_f1(tp, fp, fn):
    total = 2 * tp + fp + fn
    return rates(tp, fp, fn) | {"f1": 2 * tp / total if total else None}


def score_visual(labels, findings, qr):
    """Return the counts per split and type, and the recall per level."""
    counts = {split: {kind: [0, 0, 0] for kind in VISUAL_TYPES} for split in SPLITS}
    levels = {split: {} for split in SPLITS}
    for label in labels:
        split, fault = label["split"], label["fault_type"]
        hits, rest = match([label], findings[label["take_id"]])
        # The QR phone of the source video is in its cases too: neither right nor wrong
        phones = [
            phone
            for phone in qr
            if (phone["take_id"], phone["camera_id"])
            == (label["source_take_id"], label["camera_id"])
        ]
        for entry in rest:
            if not any(matches_label(phone, entry) for phone in phones):
                counts[split][entry["type"]][1] += 1
        if fault == "clean":
            continue
        counts[split][fault][0 if hits else 2] += 1
        level = levels[split].setdefault(fault, {}).setdefault(label["level"], [0, 0])
        level[0 if hits else 1] += 1
    splits = {
        split: {kind: with_f1(*count) for kind, count in kinds.items()}
        for split, kinds in counts.items()
    }
    by_level = {
        split: {
            kind: {
                level: {"tp": tp, "fn": fn, "recall": tp / (tp + fn)}
                for level, (tp, fn) in found.items()
            }
            for kind, found in kinds.items()
        }
        for split, kinds in levels.items()
    }
    return splits, by_level


def score_qr(qr, findings):
    """Count the real QR segments against the occlusions found on the source videos."""
    hits, false_alarms = 0, 0
    for take_id, entries in findings.items():
        phones = [phone for phone in qr if phone["take_id"] == take_id]
        occlusions = [entry for entry in entries if entry["type"] == "occlusion"]
        found, rest = match(phones, occlusions)
        hits += len(found)
        false_alarms += len(rest)
    return with_f1(hits, false_alarms, len(qr) - hits)


def evaluate_visual(output_dir, labels_dir, source_output_dir, suggest, thresholds):
    """Compare the visual reports of the cases and of the source videos with labels."""
    labels_path = labels_dir / "labels.csv"
    qr_path = labels_dir / "qr_labels.csv"
    report_path = output_dir / "visual_report.json"
    scores_path = output_dir / "visual_scores.csv"
    source_path = source_output_dir / "visual_report.json"
    labels = read_csv(labels_path, LABEL_COLUMNS, parse_visual_label)
    qr = read_csv(qr_path, QR_COLUMNS, parse_qr_label)
    findings, samples, decode_errors = load_report(report_path, VISUAL_TYPES, VISUAL_TYPES)
    source, source_samples, source_errors = load_report(source_path, VISUAL_TYPES, VISUAL_TYPES)

    for path in (report_path, source_path):
        if json.loads(path.read_bytes()).get("thresholds") != thresholds:
            sys.exit(
                f"{path} was not made with the thresholds of the config: "
                "run visual build again"
            )
    check_cases(labels, findings, labels_path, report_path)
    for label in labels:
        if (label["take_id"], label["camera_id"]) not in samples:
            sys.exit(
                f"{report_path} has no {label['take_id']}/{label['camera_id']}, "
                f"which {labels_path} lists"
            )
    for phone in qr:
        if (phone["take_id"], phone["camera_id"]) not in source_samples:
            sys.exit(
                f"{source_path} has no {phone['take_id']}/{phone['camera_id']}, "
                f"which {qr_path} lists"
            )
    rerun = "frames build and visual build"
    chain = [labels_path, output_dir / "frames.csv", scores_path, report_path]
    refuse_stale(chain, rerun)
    # The QR labels are made by watching the videos, so they may be newer than a report
    refuse_stale([source_output_dir / "frames.csv", source_path], rerun)

    splits, levels = score_visual(labels, findings, qr)
    decode_errors += source_errors
    proposals = suggest(scores_path, labels, qr)
    result = {
        "thresholds": proposals,
        "splits": splits,
        "levels": levels,
        "qr": score_qr(qr, source),
        "decode_errors": decode_errors,
    }
    path = output_dir / "visual_evaluation.json"
    try:
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        sys.exit(f"Cannot write {path}: {error.strerror}")

    for sample in decode_errors:
        print(f"{sample}: decode_error: evaluated on what could be decoded")
    for name, proposal in proposals.items():
        if proposal:
            # Fixed point: YAML would read an exponent such as 4e-05 as text
            print(f"suggested {name}: {proposal['value']:.6f}")
        elif name == "occlusion_threshold" and not all(
            proposals[other] for other in ("blur_threshold", "overexposed_threshold")
        ):
            why = "needs blur_threshold and overexposed_threshold"
            print(f"suggested {name}: none, {why}")
        else:
            print(f"suggested {name}: none, no labelled fault can be detected")
    print(f"{path}: {len(labels)} cases, {len(qr)} QR segments")
