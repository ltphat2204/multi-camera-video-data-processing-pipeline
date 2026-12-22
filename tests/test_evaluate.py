import json
import os
import subprocess
import sys

import pytest
from test_frames import ROOT

TYPES = [
    "missing_camera", "frame_gap", "freeze", "offset", "drift", "missing_coverage",
    "duplicate_pts",
]  # fmt: skip
LABELS = "take_id,source_take_id,camera_id,fault_type,level,start_s,end_s,split"
DIFFS = "take_id,camera_id,frame_index,timestamp_s,mean_abs_diff"


def label(case, kind, camera="cam01", level="", start=0, end=10, split="evaluation"):
    if kind == "clean":
        camera = start = end = ""
    return f"{case},take,{camera},{kind},{level},{start},{end},{split}"


def found(kind, camera="cam01", start=0, end=10, value=None, **extra):
    return {
        "camera_id": camera,
        "type": kind,
        "start_s": start,
        "end_s": end,
        "value": value,
    } | extra


def write_inputs(tmp_path, labels, findings, diffs=()):
    """Write the labels, a report with the findings of each case, and the differences."""
    (tmp_path / "labels").mkdir(exist_ok=True)
    (tmp_path / "results").mkdir(exist_ok=True)
    text = "\n".join([LABELS, *labels]) + "\n"
    (tmp_path / "labels/labels.csv").write_text(text, encoding="utf-8")
    # Only its age matters: written by frames build, between the labels and the report
    (tmp_path / "results/frames.csv").write_text("", encoding="utf-8")
    takes = [
        {"take_id": case, "cameras": [{"camera_id": "cam01"}], "findings": entries}
        for case, entries in findings.items()
    ]
    report = json.dumps({"thresholds": {"freeze_threshold": 0.1}, "takes": takes})
    (tmp_path / "results/temporal_report.json").write_text(report, encoding="utf-8")
    text = "\n".join([DIFFS, *diffs]) + "\n"
    (tmp_path / "results/frame_diffs.csv").write_text(text, encoding="utf-8")


def evaluate(tmp_path):
    return subprocess.run(
        [sys.executable, "-m", "src.temporal", "evaluate"]
        + ["--labels-dir", str(tmp_path / "labels")]
        + ["--output-dir", str(tmp_path / "results")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def read_evaluation(tmp_path):
    path = tmp_path / "results/temporal_evaluation.json"
    return json.loads(path.read_bytes())


def scores(tp=0, fp=0, fn=0, precision=None, recall=None):
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall}


def test_hits_misses_and_false_alarms_are_counted_by_type_and_split(tmp_path):
    write_inputs(
        tmp_path,
        [
            label("a", "offset", level=100),
            label("b", "offset", level=10),
            label("c", "clean"),
            label("d", "drift", "cam02", level=5000, split="threshold"),
        ],
        {
            "a": [found("offset", value=99.5)],
            "b": [],
            "c": [found("offset", "cam02", value=40.0)],
            "d": [found("drift", "cam02", value=5001.0)],
        },
    )

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    evaluation = read_evaluation(tmp_path)
    empty = {kind: scores() for kind in TYPES}
    assert evaluation["splits"] == {
        "threshold": empty | {"drift": scores(tp=1, precision=1.0, recall=1.0)},
        "evaluation": empty
        | {"offset": scores(tp=1, fp=1, fn=1, precision=0.5, recall=0.5)},
    }
    assert evaluation["estimates"] == [
        {
            "take_id": case,
            "camera_id": camera,
            "type": kind,
            "split": split,
            "injected": injected,
            "estimated": estimated,
            "error": error,
        }
        for case, camera, kind, split, injected, estimated, error in [
            ("a", "cam01", "offset", "evaluation", 100, 99.5, -0.5),
            ("d", "cam02", "drift", "threshold", 5000, 5001.0, 1.0),
        ]
    ]


@pytest.mark.parametrize(
    ("labelled", "reported", "expected"),
    [
        # IoU of exactly 0.5, then below it
        (("freeze", 0.4, 0.7), [("freeze", "cam01", 0.4, 1.0)], {"freeze": (1, 0, 0)}),
        (("freeze", 0.4, 0.7), [("freeze", "cam01", 0.4, 1.1)], {"freeze": (0, 1, 1)}),
        (("frame_gap", 1, 2), [("frame_gap", "cam01", 5, 6)], {"frame_gap": (0, 1, 1)}),
        # A second finding of the same fault is a false alarm
        (
            ("freeze", 1, 2),
            [("freeze", "cam01", 1, 2), ("freeze", "cam01", 1, 2)],
            {"freeze": (1, 1, 0)},
        ),
        # Wrong type, then wrong camera
        (
            ("frame_gap", 1, 2),
            [("freeze", "cam01", 1, 2)],
            {"frame_gap": (0, 0, 1), "freeze": (0, 1, 0)},
        ),
        (("offset", 0, 10), [("offset", "cam02", 0, 10)], {"offset": (0, 1, 1)}),
        # Between two cameras, neither is named
        (("offset", 0, 10), [("offset", None, 0, 10)], {"offset": (0, 1, 1)}),
        (
            ("clean", "", ""),
            [("duplicate_pts", "cam01", 1, 1)],
            {"duplicate_pts": (0, 1, 0)},
        ),
    ],
)
def test_what_counts_as_correct(tmp_path, labelled, reported, expected):
    kind, start, end = labelled
    level = 100 if kind == "offset" else ""
    write_inputs(
        tmp_path,
        [label("a", kind, level=level, start=start, end=end)],
        {"a": [found(*entry, value=100.0) for entry in reported]},
    )

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    counts = read_evaluation(tmp_path)["splits"]["evaluation"]
    assert {
        name: (entry["tp"], entry["fp"], entry["fn"])
        for name, entry in counts.items()
        if any((entry["tp"], entry["fp"], entry["fn"]))
    } == expected
    for name, entry in counts.items():
        tp, fp, fn = expected.get(name, (0, 0, 0))
        assert entry["precision"] == (tp / (tp + fp) if tp + fp else None)
        assert entry["recall"] == (tp / (tp + fn) if tp + fn else None)


def diffs(case, values, camera="cam01"):
    """Rows of a 10 fps sample; the first frame has nothing to be compared with."""
    return [
        f"{case},{camera},{index},{index / 10},{value}"
        for index, value in enumerate(["", *values])
    ]


@pytest.mark.parametrize(
    ("natural", "threshold"),
    # The first repeat differs more than the later ones, and is still taken in
    [(5.0, 2.95), (2.0, 1.45)],
)
def test_suggested_threshold_has_the_best_f1_on_the_threshold_set(
    tmp_path, natural, threshold
):
    write_inputs(
        tmp_path,
        [
            label("t", "freeze", start=0.2, end=0.5, split="threshold"),
            label("c", "clean", split="threshold"),
            label("e", "freeze", start=0.2, end=0.5),
        ],
        {"t": [], "c": [], "e": []},
        diffs("t", [6, 0.9, 0.1, 0.1, 7, 8])
        + diffs("c", [6, 6, natural, 7, 7, 8])
        # Would favour another threshold, but belongs to the evaluation set
        + diffs("e", [6, 30, 30, 30, 7, 8]),
    )

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    proposal = read_evaluation(tmp_path)["freeze_threshold"]
    assert proposal.pop("value") == pytest.approx(threshold)
    assert proposal == scores(tp=1, precision=1.0, recall=1.0) | {"f1": 1.0}
    assert f"suggested freeze_threshold: {threshold}" in result.stdout
    # The evaluation results stay in the file until the threshold is locked
    assert "precision" not in result.stdout


@pytest.mark.parametrize(
    "labels",
    [
        [label("t", "clean", split="threshold")],
        [label("t", "freeze", start=0.2, end=0.5)],  # nothing in the threshold set
    ],
)
def test_no_threshold_is_suggested_without_a_detectable_freeze(tmp_path, labels):
    write_inputs(tmp_path, labels, {"t": []}, diffs("t", [6, 0.1, 0.1, 0.1, 7]))

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    assert read_evaluation(tmp_path)["freeze_threshold"] is None


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("labels/labels.csv", None),
        ("labels/labels.csv", "take_id\n"),
        ("labels/labels.csv", f"{LABELS}\na,take,cam01,melted,,0,1,evaluation\n"),
        ("labels/labels.csv", f"{LABELS}\na,take,cam01,freeze,1,,,evaluation\n"),
        ("labels/labels.csv", f"{LABELS}\na,take,cam01,offset,,0,1,evaluation\n"),
        ("labels/labels.csv", f"{LABELS}\na,take,,clean,,,,holdout\n"),
        ("labels/labels.csv", f"{LABELS}\na,take\n"),
        # A case that only one side knows, then one listed twice
        ("labels/labels.csv", f"{LABELS}\nz,take,,clean,,,,evaluation\n"),
        (
            "labels/labels.csv",
            f"{LABELS}\n" + "a,take,,clean,,,,evaluation\n" * 2,
        ),
        ("results/temporal_report.json", None),
        ("results/temporal_report.json", "{"),
        ("results/temporal_report.json", '{"takes": [{"take_id": "a"}]}'),
        (
            "results/temporal_report.json",
            '{"takes": [{"take_id": "a", "cameras": [], "findings": '
            '[{"type": "freeze", "camera_id": "cam01"}]}]}',
        ),
        ("results/frame_diffs.csv", None),
        ("results/frame_diffs.csv", f"{DIFFS}\na,cam01,0,0.0,much\n"),
    ],
)
def test_missing_or_malformed_input_stops_the_evaluation(tmp_path, name, content):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    path = tmp_path / name
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")

    result = evaluate(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert path.name in error
    assert not (tmp_path / "results/temporal_evaluation.json").exists()


def test_samples_that_could_not_be_decoded_are_named(tmp_path):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    path = tmp_path / "results/temporal_report.json"
    report = json.loads(path.read_bytes())
    report["takes"][0]["cameras"][0]["decode_error"] = "broken"
    path.write_text(json.dumps(report), encoding="utf-8")

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "a/cam01: decode_error" in result.stdout
    assert read_evaluation(tmp_path)["decode_errors"] == ["a/cam01"]


@pytest.mark.parametrize(
    "newer", ["labels/labels.csv", "results/frames.csv"], ids=["faults", "frames"]
)
def test_results_older_than_their_inputs_are_not_scored(tmp_path, newer):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    path = tmp_path / newer
    later = (tmp_path / "results/temporal_report.json").stat().st_mtime + 60
    os.utime(path, (later, later))

    result = evaluate(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert path.name in error and "older" in error
    assert not (tmp_path / "results/temporal_evaluation.json").exists()
