import csv
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import av
import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
TAKES = ["cmu_bike02_4", "cmu_bike08_5"]
CAMERAS = ["cam01", "cam02", "cam03"]
FRAMES, RATE = 60, 30


def run(module, *args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, args)],
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
    )


def make_source(tmp_path):
    """A source laid out like Ego-Exo4D, with a low-resolution copy of each video."""
    source = tmp_path / "source"
    takes, manifest = [], ["path,md5"]
    for take in TAKES:
        videos = {}
        for number, camera in enumerate(CAMERAS):
            relative = f"frame_aligned_videos/downscaled/448/{camera}.mp4"
            video = source / "takes" / take / relative
            video.parent.mkdir(parents=True, exist_ok=True)
            # testsrc2 draws a clock, so no two frames are alike
            command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
            command += [f"testsrc2=duration={FRAMES / RATE}:size=320x240:rate={RATE}"]
            command += ["-vf", f"hue=h={90 * number}", "-pix_fmt", "yuv420p"]
            subprocess.run([*command, str(video)], check=True)
            path = f"frame_aligned_videos/{camera}.mp4"
            videos[camera] = {"0": {"relative_path": path}}
            md5 = hashlib.md5(video.read_bytes()).hexdigest()
            manifest.append(f"takes/{take}/{relative},{md5}")
        takes.append(
            {
                "take_name": take,
                "root_dir": f"takes/{take}",
                "frame_aligned_videos": videos,
            }
        )
    (source / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    (source / ".lab22").mkdir()
    with gzip.open(source / ".lab22/manifest.csv.gz", "wt", encoding="utf-8") as file:
        file.write("# vizo-manifest format=3\n" + "\n".join(manifest) + "\n")
    subset = {"source": source.as_posix(), "takes": {take: CAMERAS for take in TAKES}}
    (tmp_path / "subset.yaml").write_text(json.dumps(subset), encoding="utf-8")


def faults_build(tmp_path, config, *args):
    return run(
        "src.faults",
        "build",
        *["--config", config, "--subset", tmp_path / "subset.yaml"],
        *["--output-dir", tmp_path / "faults", "--labels-dir", tmp_path / "labels"],
        *args,
    )


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def decode(video):
    """Return (PTS in seconds, gray image) for every frame."""
    with av.open(str(video)) as container:
        return [
            (float(frame.pts * frame.time_base), frame.to_ndarray(format="gray"))
            for frame in container.decode(video=0)
        ]


def digests(directory):
    return {
        path.relative_to(directory): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.rglob("*")
        if path.is_file()
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The committed config, applied to two takes."""
    tmp_path = tmp_path_factory.mktemp("faults")
    make_source(tmp_path)
    before = digests(tmp_path / "source")
    result = faults_build(tmp_path, ROOT / "configs/faults.yaml")
    assert result.returncode == 0, result.stderr
    assert digests(tmp_path / "source") == before
    return tmp_path


def test_every_take_gets_each_case_once(built):
    labels = read_csv(built / "labels/labels.csv")
    expected = [("missing_camera", ""), ("clean", "")]
    expected += [(kind, n) for kind in ("frame_gap", "freeze") for n in ("1", "5", "15")]
    expected += [("offset", "10"), ("offset", "100")]
    expected += [("drift", "1000"), ("drift", "5000")]
    expected += [("missing_coverage", "10")] * 2

    for take, split in zip(TAKES, ["evaluation", "threshold"]):
        mine = [row for row in labels if row["source_take_id"] == take]
        assert sorted((r["fault_type"], r["level"]) for r in mine) == sorted(expected)
        assert {row["split"] for row in mine} == {split}
        # The faulty camera rotates, and includes the reference camera
        assert {row["camera_id"] for row in mine} == {"", *CAMERAS}


def test_names_and_inventory_do_not_tell_the_fault(built):
    labels = read_csv(built / "labels/labels.csv")
    rows = read_csv(built / "faults/inventory.csv")

    names = [row["take_id"] for row in labels]
    assert all(re.fullmatch("case_[0-9a-f]{8}", name) for name in names)
    assert [(row["take_id"], row["camera_id"]) for row in rows] == [
        (name, camera) for name in sorted(names) for camera in CAMERAS
    ]
    assert list(rows[0]) == ["take_id", "camera_id", "uri", "sha256"]
    for row in rows:
        uri = built / "faults" / row["take_id"] / f"{row['camera_id']}.mp4"
        assert row["uri"] == uri.as_posix()
        assert re.fullmatch("[0-9a-f]{64}", row["sha256"])


def expected_frames(label, camera):
    """Return (source frame, PTS in seconds) for every frame the label promises."""
    frames = [(i, i / RATE) for i in range(FRAMES)]
    if camera != label["camera_id"] or label["fault_type"] == "clean":
        return frames
    kind, level = label["fault_type"], int(label["level"] or 0)
    start, end = float(label["start_s"]), float(label["end_s"])
    affected = [i for i, t in frames if start - 1e-6 <= t < end - 1e-6]
    if kind == "offset":
        return [(i, t + level / 1000) for i, t in frames]
    if kind == "drift":
        return [(i, t * (1 + level / 1e6)) for i, t in frames]
    assert len(affected) == level
    if kind == "freeze":
        return [(affected[0] - 1 if i in affected else i, t) for i, t in frames]
    if kind == "missing_coverage":
        assert affected[0] == 0 or affected[-1] == FRAMES - 1
    else:
        assert kind == "frame_gap" and 0 < affected[0] and affected[-1] < FRAMES - 1
    return [(i, t) for i, t in frames if i not in affected]


def test_videos_carry_exactly_the_labelled_fault(built):
    originals = {
        camera: np.stack(
            [
                image.astype(np.int16)
                for _, image in decode(
                    built / f"source/takes/{TAKES[0]}/frame_aligned_videos"
                    f"/downscaled/448/{camera}.mp4"
                )
            ]
        )
        for camera in CAMERAS
    }
    for label in read_csv(built / "labels/labels.csv"):
        for camera in CAMERAS:
            video = built / "faults" / label["take_id"] / f"{camera}.mp4"
            sample = f"{label} {camera}"
            if label["fault_type"] == "missing_camera" and camera == label["camera_id"]:
                assert not video.exists(), sample
                continue
            frames = decode(video)
            # The source frame each decoded frame shows
            shown = [
                int(np.abs(originals[camera] - image).mean(axis=(1, 2)).argmin())
                for _, image in frames
            ]
            sources, times = zip(*expected_frames(label, camera))
            assert shown == list(sources), sample
            assert [t for t, _ in frames] == pytest.approx(times, abs=2e-6), sample


def test_frames_build_fails_only_on_the_missing_cameras(built):
    result = run(
        "src.frames",
        "build",
        *["--inventory", built / "faults/inventory.csv"],
        *["--output-dir", built / "frames"],
    )

    assert result.returncode == 1, result.stderr
    report = json.loads((built / "frames/frames_report.json").read_bytes())
    missing = [
        (row["take_id"], row["camera_id"], "missing_file")
        for row in read_csv(built / "labels/labels.csv")
        if row["fault_type"] == "missing_camera"
    ]
    errors = [(e["take_id"], e["camera_id"], e["reason"]) for e in report["errors"]]
    assert errors == sorted(missing)


def test_rebuild_names_and_places_the_faults_the_same(built, tmp_path):
    cases = [{"type": "clean"}]
    cases += [{"type": "frame_gap", "level": 5, "at": 0.5, "camera": "cam03"}]
    config = write_config(tmp_path, cases)

    result = run(
        "src.faults",
        "build",
        *["--config", config, "--subset", built / "subset.yaml"],
        *["--output-dir", tmp_path / "faults", "--labels-dir", tmp_path / "labels"],
    )

    assert result.returncode == 0, result.stderr
    labels = read_csv(built / "labels/labels.csv")
    again = read_csv(tmp_path / "labels/labels.csv")
    assert len(again) == 4 and all(row in labels for row in again)


def write_config(tmp_path, cases, threshold_take=TAKES[1]):
    config = tmp_path / "faults.yaml"
    content = {"threshold_take": threshold_take, "cases": cases}
    config.write_text(json.dumps(content), encoding="utf-8")
    return config


def assert_refused(tmp_path, result, *expected):
    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    for text in expected:
        assert text in error
    assert not (tmp_path / "faults").exists()
    assert not (tmp_path / "labels").exists()


def test_source_that_differs_from_its_md5_creates_nothing(tmp_path):
    make_source(tmp_path)
    relative = "cmu_bike08_5/frame_aligned_videos/downscaled/448/cam03.mp4"
    with (tmp_path / "source/takes" / relative).open("ab") as file:
        file.write(b"x")

    result = faults_build(tmp_path, write_config(tmp_path, [{"type": "clean"}]))

    assert_refused(tmp_path, result, "cmu_bike08_5/cam03", "MD5")


@pytest.mark.parametrize(
    "case",
    [
        {"type": "blur", "camera": "cam01"},
        {"type": "offset", "level": -10, "camera": "cam01"},
        {"type": "offset", "level": 10, "camera": "cam09"},
        {"type": "frame_gap", "level": 5, "camera": "cam01"},
        {"type": "freeze", "level": FRAMES, "at": 0.5, "camera": "cam01"},
        {"type": "clean", "camera": "cam01"},
    ],
)
def test_case_that_cannot_be_applied_creates_nothing(tmp_path, case):
    make_source(tmp_path)

    result = faults_build(tmp_path, write_config(tmp_path, [{"type": "clean"}, case]))

    assert_refused(tmp_path, result, case["type"])


@pytest.mark.parametrize("option", ["--output-dir", "--labels-dir"])
@pytest.mark.parametrize("raw", ["source", "data/raw"])
def test_writing_into_raw_data_is_refused(tmp_path, option, raw):
    make_source(tmp_path)
    before = digests(tmp_path / "source")
    config = write_config(tmp_path, [{"type": "clean"}])
    # data/raw is relative to where the command runs, so run it in the temp directory
    target = tmp_path / raw / "results"

    result = run(
        "src.faults",
        "build",
        *["--config", config, "--subset", tmp_path / "subset.yaml"],
        *["--output-dir", tmp_path / "faults", "--labels-dir", tmp_path / "labels"],
        *[option, target],
        cwd=tmp_path,
    )

    assert_refused(tmp_path, result, "Refusing")
    assert not target.exists()
    assert digests(tmp_path / "source") == before


def test_inventory_of_other_data_is_not_overwritten(tmp_path):
    make_source(tmp_path)
    inventory = tmp_path / "faults/inventory.csv"
    inventory.parent.mkdir()
    content = f"take_id,camera_id,uri,sha256\n{TAKES[0]},cam01,a.mp4,{'0' * 64}\n"
    inventory.write_text(content, encoding="utf-8")

    result = faults_build(tmp_path, write_config(tmp_path, [{"type": "clean"}]))

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "Refusing" in error and "inventory.csv" in error
    assert inventory.read_text(encoding="utf-8") == content
    assert list(inventory.parent.iterdir()) == [inventory]
    assert not (tmp_path / "labels").exists()


def test_earlier_fault_set_is_built_over(tmp_path):
    make_source(tmp_path)
    config = write_config(tmp_path, [{"type": "clean"}])
    first = faults_build(tmp_path, config)
    assert first.returncode == 0, first.stderr

    result = faults_build(tmp_path, config)

    assert result.returncode == 0, result.stderr
