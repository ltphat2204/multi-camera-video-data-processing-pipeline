import csv

import pytest
from test_frames import make_video, run_build, write_inventory
from test_temporal import read_report, run_temporal

# Frames 4-6 are dropped and fps repeats frame 3 in their place, so the PTS stay regular
# Lossless, so that the repeats stay identical through the encoder
FREEZE = ["-vf", "select='not(between(n,4,6))',fps=10", "-qp", "0"]
FROZEN = {
    "camera_id": "cam02",
    "type": "freeze",
    "severity": "suspicion",
    "start_s": 0.4,
    "end_s": 0.7,
    "value": 3,
}


def write_config(tmp_path, threshold):
    path = tmp_path / "temporal.yaml"
    path.write_text(f"freeze_threshold: {threshold}\n", encoding="utf-8")
    return str(path)


def read_diffs(tmp_path):
    path = tmp_path / "results/frame_diffs.csv"
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_frozen_picture_is_a_suspicion_and_motion_is_not(tmp_path):
    write_inventory(
        tmp_path,
        cam01=make_video(tmp_path / "cam01.mp4"),
        cam02=make_video(tmp_path / "cam02.mp4", *FREEZE),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "take_a/cam02: freeze (suspicion)" in result.stdout
    [take] = read_report(tmp_path)["takes"]
    assert take["findings"] == [FROZEN]

    rows = read_diffs(tmp_path)
    assert list(rows[0]) == [
        "take_id", "camera_id", "frame_index", "timestamp_s", "mean_abs_diff"
    ]  # fmt: skip
    assert [(row["camera_id"], row["frame_index"]) for row in rows] == [
        (camera, str(index)) for camera in ("cam01", "cam02") for index in range(10)
    ]
    assert rows[13]["timestamp_s"] == "0.3"
    # The first frame of a sample has nothing to be compared with
    assert {row["mean_abs_diff"] for row in rows[::10]} == {""}
    moving = [float(row["mean_abs_diff"]) for row in rows[1:10]]
    frozen = [float(row["mean_abs_diff"]) for row in rows[14:17]]
    assert max(frozen) < 0.01 < min(moving)


@pytest.mark.parametrize(
    ("threshold", "intervals"), [(1000, [(0.1, 1.0, 9)]), ("1.0e-12", [(0.4, 0.7, 3)])]
)
def test_threshold_comes_from_the_config(tmp_path, threshold, intervals):
    write_inventory(tmp_path, cam02=make_video(tmp_path / "cam02.mp4", *FREEZE))
    run_build(tmp_path)

    result = run_temporal(tmp_path, "--config", write_config(tmp_path, threshold))

    assert result.returncode == 0, result.stderr
    report = read_report(tmp_path)
    assert report["thresholds"] == {"freeze_threshold": float(threshold)}
    [take] = report["takes"]
    assert [
        (finding["start_s"], finding["end_s"], finding["value"])
        for finding in take["findings"]
    ] == intervals


@pytest.mark.parametrize("threshold", ["", 0, -1, "low", True, ".nan"])
def test_invalid_threshold_stops_the_build(tmp_path, threshold):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    run_build(tmp_path)

    result = run_temporal(tmp_path, "--config", write_config(tmp_path, threshold))

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "freeze_threshold" in error
    assert not (tmp_path / "results/temporal_report.json").exists()


def truncate(video):
    video.write_bytes(video.read_bytes()[: video.stat().st_size // 2])


def delete(video):
    video.unlink()


@pytest.mark.parametrize("damage", [truncate, delete])
def test_damaged_sample_does_not_stop_the_others(tmp_path, damage):
    # The index is in front, so a cut file still opens
    bad = make_video(tmp_path / "bad.mp4", "-movflags", "+faststart")
    write_inventory(
        tmp_path, cam01=bad, cam02=make_video(tmp_path / "cam02.mp4", *FREEZE)
    )
    run_build(tmp_path)
    damage(bad)  # after the frame manifest was built

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    assert "take_a/cam01: decode_error" in result.stdout
    [take] = read_report(tmp_path)["takes"]
    assert take["findings"] == [FROZEN]
    broken, good = take["cameras"]
    assert "bad.mp4" in broken["decode_error"]
    assert "decode_error" not in good
    assert [row["camera_id"] for row in read_diffs(tmp_path)].count("cam02") == 10


def test_identical_frames_without_advancing_pts_are_not_a_freeze(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4", *FREEZE))
    run_build(tmp_path)
    path = tmp_path / "results/frames.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    cells = lines[6].split(",")  # frame 5, in the middle of the repeats
    cells[5] = cells[7] = ""
    lines[6] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert [
        (finding["start_s"], finding["end_s"], finding["value"])
        for finding in take["findings"]
    ] == [(0.4, 0.5, 1)]


def test_no_video_left_to_decode_fails_the_build(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    write_inventory(tmp_path, cam01=video, cam02=video)
    run_build(tmp_path)
    video.unlink()

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert all("decode_error" in camera for camera in take["cameras"])
    assert read_diffs(tmp_path) == []
    assert (tmp_path / "results/alignment.csv").is_file()
