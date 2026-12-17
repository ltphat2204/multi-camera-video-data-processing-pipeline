import json
import os
import subprocess
import sys

import pytest
from test_frames import ROOT

TYPES = ["blur", "underexposed", "overexposed", "occlusion"]
LABELS = "take_id,source_take_id,camera_id,fault_type,level,start_s,end_s,split"
QR = "take_id,camera_id,start_s,end_s"
SCORES = (
    "take_id,camera_id,frame_index,timestamp_s,"
    "brightness,black_ratio,clipped_ratio,sharpness,occlusion"
)


THRESHOLDS = {
    "underexposed_threshold": 40,
    "overexposed_threshold": 215,
    "blur_threshold": 0.4,
    "occlusion_threshold": 0.2,
}


def write_config(tmp_path, **changed):
    config = THRESHOLDS | changed
    text = "".join(f"{name}: {value}\n" for name, value in config.items())
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")


def label(case, kind, level="", start=4, end=5, split="evaluation", camera="cam01"):
    if kind == "clean":
        start = end = ""
    return f"{case},take,{camera},{kind},{level},{start},{end},{split}"


def found(kind, start=4, end=5, camera="cam01"):
    return {"camera_id": camera, "type": kind, "start_s": start, "end_s": end}


def write_report(path, findings, cameras=("cam01",)):
    takes = [
        {
            "take_id": take,
            "cameras": [{"camera_id": camera} for camera in cameras],
            "findings": entries,
        }
        for take, entries in findings.items()
    ]
    report = {"thresholds": THRESHOLDS, "takes": takes}
    path.write_text(json.dumps(report), encoding="utf-8")


def write_inputs(tmp_path, labels, findings, qr=(), source=()):
    """Write the labels and reports of the cases, then those of the source videos."""
    write_config(tmp_path)
    for name in ("labels", "results", "source"):
        (tmp_path / name).mkdir()
    for name, lines in (("labels.csv", [LABELS, *labels]), ("qr_labels.csv", [QR, *qr])):
        text = "\n".join(lines) + "\n"
        (tmp_path / "labels" / name).write_text(text, encoding="utf-8")
    for directory, takes in (("results", findings), ("source", {"take": list(source)})):
        # Only its age matters: written by frames build, before the report
        (tmp_path / directory / "frames.csv").write_text("", encoding="utf-8")
        if directory == "results":
            write_scores(tmp_path, {})
        write_report(tmp_path / directory / "visual_report.json", takes)


def frames(at=range(4, 7), **values):
    """Ten frames at 10 fps as (brightness, sharpness, occlusion); some are changed."""
    normal = {"brightness": 120, "sharpness": 1.0, "occlusion": 0.0}
    return [normal | (values if i in at else {}) for i in range(10)]


def write_scores(tmp_path, cases):
    lines = [SCORES]
    for case, scores_of_case in cases.items():
        lines += [
            f"{case},cam01,{i},{i / 10},{row['brightness']},0.0,0.0,"
            f"{row['sharpness']},{row['occlusion']}"
            for i, row in enumerate(scores_of_case)
        ]
    path = tmp_path / "results/visual_scores.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def evaluate(tmp_path):
    return subprocess.run(
        [sys.executable, "-m", "src.visual", "evaluate"]
        + ["--labels-dir", str(tmp_path / "labels")]
        + ["--output-dir", str(tmp_path / "results")]
        + ["--source-output-dir", str(tmp_path / "source")]
        + ["--config", str(tmp_path / "config.yaml")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def read_evaluation(tmp_path):
    return json.loads((tmp_path / "results/visual_evaluation.json").read_bytes())


def scores(tp=0, fp=0, fn=0, precision=None, recall=None, f1=None):
    counts = {"tp": tp, "fp": fp, "fn": fn}
    return counts | {"precision": precision, "recall": recall, "f1": f1}


def counted(tmp_path, split="evaluation"):
    entries = read_evaluation(tmp_path)["splits"][split]
    return {
        kind: (entry["tp"], entry["fp"], entry["fn"])
        for kind, entry in entries.items()
        if any((entry["tp"], entry["fp"], entry["fn"]))
    }


def test_counts_and_rates_by_type_split_and_level(tmp_path):
    write_inputs(
        tmp_path,
        [
            label("a", "blur", "gauss1"),
            label("b", "blur", "motion21"),
            label("c", "clean"),
            label("d", "underexposed", "-2", split="threshold"),
        ],
        {
            "a": [found("blur")],
            "b": [],
            # A naturally dark segment has no label, so it is a false alarm
            "c": [found("underexposed", 0, 1), found("blur")],
            "d": [found("underexposed")],
        },
    )

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    evaluation = read_evaluation(tmp_path)
    empty = {kind: scores() for kind in TYPES}
    assert evaluation["splits"] == {
        "threshold": empty
        | {"underexposed": scores(1, precision=1.0, recall=1.0, f1=1.0)},
        "evaluation": empty
        | {
            "blur": scores(1, 1, 1, precision=0.5, recall=0.5, f1=0.5),
            "underexposed": scores(fp=1, precision=0.0, f1=0.0),
        },
    }
    assert evaluation["levels"] == {
        "threshold": {"underexposed": {"-2": {"tp": 1, "fn": 0, "recall": 1.0}}},
        "evaluation": {
            "blur": {
                "gauss1": {"tp": 1, "fn": 0, "recall": 1.0},
                "motion21": {"tp": 0, "fn": 1, "recall": 0.0},
            }
        },
    }
    assert evaluation["qr"] == scores()
    assert evaluation["decode_errors"] == []
    # The results stay in the file until the thresholds are locked
    assert "precision" not in result.stdout


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        # IoU of exactly 0.5, then below it
        ([found("blur", 4, 6)], {"blur": (1, 0, 0)}),
        ([found("blur", 4, 6.1)], {"blur": (0, 1, 1)}),
        # A second finding of the same fault is a false alarm
        ([found("blur"), found("blur")], {"blur": (1, 1, 0)}),
        # Wrong type, then wrong camera
        ([found("occlusion")], {"blur": (0, 0, 1), "occlusion": (0, 1, 0)}),
        ([found("blur", camera="cam02")], {"blur": (0, 1, 1)}),
    ],
)
def test_what_counts_as_correct(tmp_path, reported, expected):
    write_inputs(tmp_path, [label("a", "blur", "gauss2")], {"a": reported})

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    assert counted(tmp_path) == expected


def test_qr_segments_are_left_out_of_cases_and_scored_once_on_the_source(tmp_path):
    write_inputs(
        tmp_path,
        [
            label("a", "clean"),
            label("b", "occlusion", "50"),
            label("c", "clean", camera="cam02"),
        ],
        {
            # The QR phone of the source sample, seen again in its cases
            "a": [found("occlusion", 1, 2)],
            "b": [found("occlusion", 1, 2), found("occlusion")],
            # Another camera of the take has no QR segment there
            "c": [found("occlusion", 1, 2, camera="cam02")],
        },
        qr=["take,cam01,1,2", "take,cam01,8,9"],
        source=[found("occlusion", 1, 2), found("occlusion", 6, 7), found("blur")],
    )
    write_report(
        tmp_path / "results/visual_report.json",
        {
            "a": [found("occlusion", 1, 2)],
            "b": [found("occlusion", 1, 2), found("occlusion")],
            "c": [found("occlusion", 1, 2, camera="cam02")],
        },
        cameras=("cam01", "cam02"),
    )

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    assert counted(tmp_path) == {"occlusion": (1, 1, 0)}
    assert read_evaluation(tmp_path)["qr"] == scores(
        1, 1, 1, precision=0.5, recall=0.5, f1=0.5
    )


def test_samples_that_could_not_be_decoded_are_named(tmp_path):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    for directory in ("results", "source"):
        path = tmp_path / directory / "visual_report.json"
        report = json.loads(path.read_bytes())
        report["takes"][0]["cameras"][0]["decode_error"] = "broken"
        path.write_text(json.dumps(report), encoding="utf-8")

    result = evaluate(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "a/cam01: decode_error" in result.stdout
    assert read_evaluation(tmp_path)["decode_errors"] == ["a/cam01", "take/cam01"]


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("labels/labels.csv", None),
        ("labels/labels.csv", "take_id\n"),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "freeze")),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "blur", "", 4, 5)),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "blur", "gauss1", "", "")),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "clean", split="holdout")),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "clean", camera="")),
        # A case that only one side knows, one listed twice, a camera it has not
        ("labels/labels.csv", f"{LABELS}\n" + label("z", "clean")),
        ("labels/labels.csv", f"{LABELS}\n" + (label("a", "clean") + "\n") * 2),
        ("labels/labels.csv", f"{LABELS}\n" + label("a", "clean", camera="cam09")),
        ("labels/qr_labels.csv", None),
        ("labels/qr_labels.csv", f"{QR}\ntake,cam01,2,1\n"),
        ("labels/qr_labels.csv", f"{QR}\ntake,cam01,,1\n"),
        # A sample that the source report does not have
        ("labels/qr_labels.csv", f"{QR}\ntake,cam09,1,2\n"),
        ("results/visual_report.json", None),
        ("results/visual_report.json", '{"takes": [{"take_id": "a"}]}'),
        (
            "results/visual_report.json",
            '{"takes": [{"take_id": "a", "cameras": [], "findings": '
            '[{"type": "blur", "camera_id": "cam01"}]}]}',
        ),
        ("source/visual_report.json", "{"),
        ("results/visual_scores.csv", None),
        ("results/visual_scores.csv", "take_id\n"),
        ("results/visual_scores.csv", f"{SCORES}\na,cam01,0,0,dark,0,0,1,0\n"),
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
    assert not (tmp_path / "results/visual_evaluation.json").exists()


@pytest.mark.parametrize(
    "newer",
    [
        "labels/labels.csv",
        "results/frames.csv",
        "results/visual_scores.csv",
        "source/frames.csv",
    ],
)
def test_results_older_than_their_inputs_are_not_scored(tmp_path, newer):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    path = tmp_path / newer
    later = path.stat().st_mtime + 60
    os.utime(path, (later, later))

    result = evaluate(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert path.name in error and "older" in error
    assert not (tmp_path / "results/visual_evaluation.json").exists()


@pytest.mark.parametrize("directory", ["results", "source"])
@pytest.mark.parametrize("recorded", [THRESHOLDS | {"blur_threshold": 0.5}, None])
def test_report_made_with_other_thresholds_is_not_scored(tmp_path, directory, recorded):
    write_inputs(tmp_path, [label("a", "clean")], {"a": []})
    path = tmp_path / directory / "visual_report.json"
    report = json.loads(path.read_bytes())
    report["thresholds"] = recorded
    path.write_text(json.dumps(report), encoding="utf-8")

    result = evaluate(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert str(path) in error and "thresholds" in error
    assert not (tmp_path / "results/visual_evaluation.json").exists()


def suggest(tmp_path, labels, cases, qr=()):
    """Evaluate hand-written score tables; return the result and suggested values."""
    write_inputs(tmp_path, labels, {case: [] for case in cases}, qr)
    write_scores(tmp_path, cases)
    # The score table is made after the frame manifest and before the report
    write_report(tmp_path / "results/visual_report.json", {case: [] for case in cases})
    result = evaluate(tmp_path)
    assert result.returncode == 0, result.stderr
    return result, read_evaluation(tmp_path)["thresholds"]


def threshold_label(case, kind, start=0.4, end=0.7, split="threshold"):
    return label(case, kind, "" if kind == "clean" else "1", start, end, split)


FAULTS = {
    "under": frames(brightness=20),
    # Blurred and overexposed frames lost texture too, more than the covered ones
    "over": frames(brightness=230, occlusion=0.9),
    "blur": frames(sharpness=0.2, occlusion=0.9),
    "covered": frames(occlusion=0.5),
}
FAULT_LABELS = [
    threshold_label("under", "underexposed"),
    threshold_label("over", "overexposed"),
    threshold_label("blur", "blur"),
    threshold_label("covered", "occlusion"),
]


def values(proposals):
    return {name: found and found["value"] for name, found in proposals.items()}


def test_each_threshold_is_the_middle_of_its_best_range(tmp_path):
    result, proposals = suggest(tmp_path, FAULT_LABELS, FAULTS)

    assert values(proposals) == {
        "underexposed_threshold": 70,
        "overexposed_threshold": 175,
        "blur_threshold": 0.6,
        "occlusion_threshold": 0.25,
    }
    hit = scores(1, precision=1.0, recall=1.0, f1=1.0)
    # Occlusion comes last: blur and overexposure already leave their frames out
    for found in proposals.values():
        assert {key: found[key] for key in hit} == hit
    assert "suggested blur_threshold: 0.600000" in result.stdout
    assert "precision" not in result.stdout


def test_occlusion_takes_the_top_of_its_best_range(tmp_path):
    covered = frames(occlusion=0.5)
    covered[4]["occlusion"] = 0.3

    _, proposals = suggest(tmp_path, FAULT_LABELS, FAULTS | {"covered": covered})

    # Every limit up to 0.5 finds it; between 0.3 and 0.5 people nearby are left out best
    assert values(proposals)["occlusion_threshold"] == 0.4


def test_the_evaluation_set_does_not_move_a_threshold(tmp_path):
    labels = [*FAULT_LABELS, threshold_label("held", "clean", split="evaluation")]
    held = frames(brightness=50, sharpness=0.8, occlusion=0.3)

    _, proposals = suggest(tmp_path, labels, FAULTS | {"held": held})

    assert values(proposals) == {
        "underexposed_threshold": 70,
        "overexposed_threshold": 175,
        "blur_threshold": 0.6,
        "occlusion_threshold": 0.25,
    }


@pytest.mark.parametrize(
    ("flagged", "expected"),
    [
        # A gap of one frame (0.1 s) is joined into the labelled interval
        ((4, 6, 7), 0.6),
        # A gap of exactly 0.2 s is not, and neither half overlaps enough
        ((4, 7), None),
    ],
)
def test_frames_are_grouped_as_in_the_real_run(tmp_path, flagged, expected):
    _, proposals = suggest(
        tmp_path,
        [threshold_label("a", "blur", 0.4, 0.8)],
        {"a": frames(flagged, sharpness=0.2)},
    )

    assert values(proposals)["blur_threshold"] == expected


def test_the_qr_phone_of_the_source_is_not_a_false_alarm(tmp_path):
    case = frames(occlusion=0.5)
    case[0:2] = frames((0, 1), occlusion=0.5)[0:2]

    _, proposals = suggest(
        tmp_path,
        [*FAULT_LABELS[1:3], threshold_label("a", "occlusion")],
        {"over": FAULTS["over"], "blur": FAULTS["blur"], "a": case},
        qr=["take,cam01,0,0.2"],
    )

    assert proposals["occlusion_threshold"]["fp"] == 0


def test_a_type_no_threshold_can_detect_gets_no_suggestion(tmp_path):
    result, proposals = suggest(
        tmp_path,
        [threshold_label("under", "underexposed"), threshold_label("a", "blur")],
        {"under": FAULTS["under"], "a": frames()},
    )

    assert values(proposals) == {
        "underexposed_threshold": 70,
        "overexposed_threshold": None,
        "blur_threshold": None,
        # It depends on the two above
        "occlusion_threshold": None,
    }
    assert "suggested blur_threshold: none" in result.stdout
    assert "needs blur_threshold and overexposed_threshold" in result.stdout


def test_suggestion_reaches_the_best_when_the_middle_of_the_range_does_not(tmp_path):
    case = frames()
    # 0.503 and 0.497 are tried as 0.5, the middle of the best range 0.2 to 0.8.
    # At 0.5 itself only the last one is flagged, as a second finding: a false alarm
    sharpness = [0.8, 0.8, 1, 1, 0.2, 0.2, 0.2, 0.503, 0.503, 0.497]
    for row, value in zip(case, sharpness):
        row["sharpness"] = value

    _, proposals = suggest(tmp_path, [threshold_label("a", "blur")], {"a": case})

    blur = proposals["blur_threshold"]
    assert blur["value"] in (0.35, 0.65)
    assert (blur["tp"], blur["fp"], blur["f1"]) == (1, 0, 1.0)
