import csv
import json
import subprocess
import sys
from itertools import pairwise

import pytest
from test_frames import ROOT, make_video, read_frames, run_build, write_inventory

COLUMNS = [
    "take_id", "reference_camera_id", "reference_frame_index",
    "reference_timestamp_s", "camera_id", "frame_index", "timestamp_s",
    "delta_s", "capture_delta_s", "status",
]  # fmt: skip


def run_temporal(tmp_path, *options):
    return subprocess.run(
        [sys.executable, "-m", "src.temporal", "build"]
        + ["--inventory", str(tmp_path / "inventory.csv")]
        + ["--output-dir", str(tmp_path / "results"), *options],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def read_alignment(tmp_path):
    path = tmp_path / "results/alignment.csv"
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def read_report(tmp_path):
    return json.loads((tmp_path / "results/temporal_report.json").read_bytes())


TIMESYNC = ["time", "global_time"]


def test_clean_cameras_are_matched_frame_by_frame(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    write_inventory(tmp_path, cam02=video, cam01=video, cam03=video)
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    rows = read_alignment(tmp_path)
    assert list(rows[0]) == COLUMNS
    # The reference is the first camera of the inventory, not of the alphabet
    assert [list(row.values()) for row in rows[:2]] == [
        ["take_a", "cam02", "0", "0.0", camera, "0", "0.0", "0.0", "", "matched"]
        for camera in ("cam01", "cam03")
    ]
    assert [
        (row["reference_frame_index"], row["camera_id"], row["frame_index"])
        for row in rows
    ] == [
        (str(index), camera, str(index))
        for index in range(10)
        for camera in ("cam01", "cam03")
    ]
    assert {row["status"] for row in rows} == {"matched"}
    [take] = read_report(tmp_path)["takes"]
    assert take == {
        "take_id": "take_a",
        "reference_camera_id": "cam02",
        "tolerance_s": 0.05,
        "timing_limit": None,
        "cameras": [
            {
                "camera_id": camera,
                "frames": 10,
                "matched_frames": 10,
                "matched_ratio": 1.0,
                "coverage": {"start_s": 0.0, "end_s": 0.9},
                "delta_s": None
                if camera == "cam02"
                else {"first": 0.0, "last": 0.0, "median": 0.0, "max_abs": 0.0},
                "capture_delta_s": None,
                "capture_limit": "no_timesync",
            }
            for camera in ("cam02", "cam01", "cam03")
        ],
        "findings": [],
    }


def edit_lines(path, change):
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(change(lines)) + "\n", encoding="utf-8")


def test_missing_first_camera_is_reported_and_every_take_is_processed(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    gone = make_video(tmp_path / "gone.mp4")
    write_inventory(tmp_path, cam01=gone, cam02=video, cam03=video, extra=video)
    gone.unlink()
    inventory = tmp_path / "inventory.csv"
    # A second take, listed after the broken one
    edit_lines(
        inventory,
        lambda lines: lines + [lines[2].replace("take_a,", "take_b,")],
    )
    run_build(tmp_path)
    # Dropped after the frames build: in the frame manifest but not in the inventory
    edit_lines(inventory, lambda lines: [x for x in lines if ",extra," not in x])

    result = run_temporal(tmp_path)

    assert result.returncode == 1
    assert result.stderr == ""
    assert "take_a/cam01: missing_camera" in result.stdout
    first, second = read_report(tmp_path)["takes"]
    assert first["reference_camera_id"] == "cam02"
    assert [camera["camera_id"] for camera in first["cameras"]] == [
        "cam01", "cam02", "cam03"
    ]  # fmt: skip
    assert first["cameras"][0] == {
        "camera_id": "cam01",
        "frames": 0,
        "matched_frames": 0,
        "matched_ratio": 0.0,
        "coverage": None,
        "delta_s": None,
        "capture_delta_s": None,
        "capture_limit": "no_timesync",
    }
    assert first["findings"] == [
        {
            "camera_id": "cam01",
            "type": "missing_camera",
            "severity": "error",
            "start_s": 0.0,
            "end_s": 0.9,
            "value": None,
        }
    ]
    assert (second["take_id"], second["findings"]) == ("take_b", [])
    rows = read_alignment(tmp_path)
    missing = [row for row in rows if row["camera_id"] == "cam01"]
    assert [row["reference_frame_index"] for row in missing] == list("0123456789")
    assert {(row["frame_index"], row["status"]) for row in missing} == {
        ("", "unmatched")
    }
    assert "extra" not in {row["camera_id"] for row in rows}


@pytest.mark.parametrize(
    ("rate", "tolerance", "matches", "delta"),
    # 80 ms late: under half a period at 5 fps, two whole frames at 25 fps
    [(5, 0.1, [(n, n) for n in range(5)], 0.08),
     (25, 0.02, [(n + 2, n) for n in range(23)], 0.0)],
)  # fmt: skip
def test_tolerance_follows_the_frame_rate(tmp_path, rate, tolerance, matches, delta):
    fps = ["-vf", f"fps={rate}"]
    write_inventory(
        tmp_path,
        cam01=make_video(tmp_path / "cam01.mp4", *fps),
        cam02=make_video(tmp_path / "cam02.mp4", *fps, "-output_ts_offset", "0.08"),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    # At 25 fps the same delay is over the tolerance, so it is also an offset
    assert result.returncode == (rate == 25), result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert take["tolerance_s"] == tolerance
    rows = read_alignment(tmp_path)
    matched = [row for row in rows if row["status"] == "matched"]
    assert [
        (int(row["reference_frame_index"]), int(row["frame_index"])) for row in matched
    ] == matches
    assert {float(row["delta_s"]) for row in matched} == {delta}
    # Timestamps are not shifted to a common start
    assert matched[0]["timestamp_s"] != "0.0"
    # Every frame of either camera is in exactly one row
    for column in ("reference_frame_index", "frame_index"):
        listed = [int(row[column]) for row in rows if row[column]]
        assert sorted(listed) == list(range(rate))


def test_each_frame_is_matched_once(tmp_path):
    write_inventory(
        tmp_path,
        cam01=make_video(tmp_path / "cam01.mp4"),
        cam02=make_video(tmp_path / "cam02.mp4", "-vf", "fps=20"),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    rows = read_alignment(tmp_path)
    assert [row["frame_index"] for row in rows if row["status"] == "matched"] == [
        str(index) for index in range(0, 20, 2)
    ]
    alone = [row for row in rows if row["status"] == "unmatched"]
    assert [(row["reference_frame_index"], row["frame_index"]) for row in alone] == [
        ("", str(index)) for index in range(1, 20, 2)
    ]


def test_frames_without_pts_are_listed_but_not_matched(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    write_inventory(tmp_path, cam01=video, cam02=video, cam03=video)
    run_build(tmp_path)

    def blank(lines):
        for index, line in enumerate(lines):
            cells = line.split(",")
            if (cells[1], cells[4]) in (("cam01", "2"), ("cam02", "5")):
                cells[5] = cells[7] = ""
                lines[index] = ",".join(cells)
        return lines

    edit_lines(tmp_path / "results/frames.csv", blank)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    alone = [
        list(row.values())[2:-1]
        for row in read_alignment(tmp_path)
        if row["status"] == "unmatched"
    ]
    assert alone == [
        ["2", "", "cam02", "", "", "", ""],
        ["2", "", "cam03", "", "", "", ""],
        ["5", "0.5", "cam02", "", "", "", ""],
        ["", "", "cam02", "2", "0.2", "", ""],
        ["", "", "cam02", "5", "", "", ""],
        ["", "", "cam03", "2", "0.2", "", ""],
    ]
    [take] = read_report(tmp_path)["takes"]
    assert [
        (camera["frames"], camera["matched_frames"]) for camera in take["cameras"]
    ] == [(10, 9), (10, 8), (10, 9)]


def test_camera_with_no_pts_at_all_is_missing(tmp_path):
    write_inventory(
        tmp_path,
        cam01=make_video(tmp_path / "cam01.h264"),
        cam02=make_video(tmp_path / "cam02.mp4"),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 1
    [take] = read_report(tmp_path)["takes"]
    assert take["reference_camera_id"] == "cam02"
    assert [finding["camera_id"] for finding in take["findings"]] == ["cam01"]
    rows = read_alignment(tmp_path)
    own = [row["frame_index"] for row in rows if row["frame_index"]]
    assert own == list("0123456789")


@pytest.mark.parametrize(
    "content",
    [
        None,
        "take_id,camera_id\ntake_a,cam01\n",
        "HEADERtake_a,cam01,a.mp4,0,0,0.5,1/1000,0.0\n",
        "HEADERtake_a,cam01,a.mp4,0,0,0,1/0,0.0\n",
        "HEADERtake_a,cam01,a.mp4,0,0,0,,0.0\n",
    ],
)
def test_missing_or_malformed_frame_manifest_stops_the_build(tmp_path, content):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    run_build(tmp_path)
    path = tmp_path / "results/frames.csv"
    if content is None:
        path.unlink()
    else:
        header = path.read_text(encoding="utf-8").splitlines()[0] + "\n"
        path.write_text(content.replace("HEADER", header))

    result = run_temporal(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "frames.csv" in error
    assert not (tmp_path / "results/temporal_report.json").exists()


def test_frame_gaps_are_attributed_to_the_camera_that_lost_them(tmp_path):
    def drop(name, frames):
        select = f"select='not(between(n,{frames}))'"
        return make_video(tmp_path / name, "-vf", select, "-fps_mode", "passthrough")

    write_inventory(
        tmp_path,
        cam01=drop("cam01.mp4", "5,7"),  # the reference
        cam02=drop("cam02.mp4", "4,4"),
        cam03=make_video(tmp_path / "cam03.mp4"),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    assert "take_a/cam02: frame_gap (error)" in result.stdout
    [take] = read_report(tmp_path)["takes"]
    assert take["findings"] == [
        {
            "camera_id": camera,
            "type": "frame_gap",
            "severity": "error",
            "start_s": start,
            "end_s": end,
            "value": lost,
        }
        for camera, start, end, lost in (("cam01", 0.5, 0.8, 3), ("cam02", 0.4, 0.5, 1))
    ]


def test_rounded_pts_are_not_frame_gaps(tmp_path):
    # 30 fps in a 1/1000 time base gives steps of both 33 and 34 ms
    # Retimed, not fps=30: repeated frames would be reported as frozen
    video = make_video(
        tmp_path / "video.mp4",
        *(
            "-vf",
            "settb=1/1000,setpts=N*1000/30",
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1/1000",
        ),
    )
    write_inventory(tmp_path, cam01=video, cam02=video)
    run_build(tmp_path)
    pts = [int(row["pts"]) for row in read_frames(tmp_path)[:10]]
    assert {later - time for time, later in pairwise(pts)} == {33, 34}

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert take["findings"] == []


def test_duplicate_pts_is_reported_and_the_take_is_still_matched(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    write_inventory(tmp_path, cam01=video, cam02=video)
    run_build(tmp_path)

    def repeat(lines):
        for index, line in enumerate(lines):
            cells = line.split(",")
            if (cells[1], cells[4]) == ("cam02", "4"):
                cells[5], cells[7] = "300", "0.3"  # those of frame 3
                lines[index] = ",".join(cells)
        return lines

    edit_lines(tmp_path / "results/frames.csv", repeat)

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    assert "take_a/cam02: duplicate_pts (error)" in result.stdout
    [take] = read_report(tmp_path)["takes"]
    # The repeated time leaves no frame at 0.4, so the step after it is a gap
    assert [
        (f["camera_id"], f["type"], f["start_s"], f["end_s"], f["value"])
        for f in take["findings"]
    ] == [
        ("cam02", "duplicate_pts", 0.3, 0.3, None),
        ("cam02", "frame_gap", 0.4, 0.5, 1),
    ]
    assert len(read_alignment(tmp_path)) == 11


def write_timesync(source, cameras, start, end, blank=()):
    """Write the timesync of take_a: 20 global_time ticks per second.

    cameras maps each camera to the extra ticks per row by which its capture is late.
    blank lists (camera, data row) cells to leave empty.
    """
    take = {"take_name": "take_a", "capture": {"root_dir": "captures/cap"}}
    take |= {"timesync_start_idx": start, "timesync_end_idx": end}
    (source / "takes.json").write_text(json.dumps([take]), encoding="utf-8")
    lines = [[f"{camera}_{name}" for camera in cameras for name in TIMESYNC]]
    for row in range(end + 2):
        cells = []
        for camera, late in cameras.items():
            ticks = "" if (camera, row) in blank else 1000 + (2 + late) * row
            cells += [row / 10, ticks]
        lines.append(cells)
    path = source / "captures/cap/timesync.csv"
    path.parent.mkdir(parents=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        csv.writer(file).writerows(lines)


def take_videos(source, **options):
    folder = source / "takes/take_a"
    folder.mkdir(parents=True)
    return {
        camera: make_video(folder / f"{camera}.mp4", *extra)
        for camera, extra in options.items()
    }


def test_capture_delta_comes_from_the_timesync_rows_of_the_take(tmp_path):
    source = tmp_path / "source"
    write_inventory(tmp_path, **take_videos(source, cam01=[], cam02=[]))
    write_timesync(source, {"cam01": 0, "cam02": 0.1}, start=3, end=13)
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    rows = read_alignment(tmp_path)
    # Frame i is data row 3 + i, where cam02 is 0.1 * (3 + i) ticks late
    assert [float(row["capture_delta_s"]) for row in rows] == pytest.approx(
        [0.005 * (3 + i) for i in range(10)]
    )
    assert {row["delta_s"] for row in rows} == {"0.0"}
    [take] = read_report(tmp_path)["takes"]
    reference, other = take["cameras"]
    assert (reference["capture_delta_s"], reference["capture_limit"]) == (None, None)
    assert other["capture_delta_s"] == pytest.approx(
        {"first": 0.015, "last": 0.06, "median": 0.0375, "max_abs": 0.06}
    )
    assert other["capture_limit"] is None


def test_capture_delta_is_blank_when_the_timesync_cannot_be_used(tmp_path):
    source = tmp_path / "source"
    short = ["-frames:v", "9"]
    videos = take_videos(source, cam01=[], cam02=short, cam03=[], cam04=[])
    write_inventory(tmp_path, **videos)
    # cam04 has no columns; cam03 has one empty cell in the take, at frame 4
    cameras = {"cam01": 0, "cam02": 0, "cam03": 0}
    write_timesync(source, cameras, start=3, end=13, blank={("cam03", 7)})
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    # cam02 is one frame short, which is also missing coverage
    assert result.returncode == 1, result.stderr
    rows = read_alignment(tmp_path)
    filled = {
        camera: [
            row["reference_frame_index"]
            for row in rows
            if row["camera_id"] == camera and row["capture_delta_s"]
        ]
        for camera in ("cam02", "cam03", "cam04")
    }
    assert filled == {"cam02": [], "cam03": list("012356789"), "cam04": []}
    [take] = read_report(tmp_path)["takes"]
    assert [camera["capture_limit"] for camera in take["cameras"]] == [
        None, "row_count_mismatch", "missing_values", "no_timesync"
    ]  # fmt: skip


def timing_findings(tmp_path, faulty, *options):
    """Run a three-camera take of 10 frames at 10 fps with one camera altered."""
    clean = make_video(tmp_path / "clean.mp4")
    videos = dict.fromkeys(("cam01", "cam02", "cam03"), clean)
    videos[faulty] = make_video(tmp_path / "faulty.mp4", *options)
    write_inventory(tmp_path, **videos)
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert take["timing_limit"] is None
    for found in take["findings"]:
        assert f"take_a/{faulty}: {found['type']} (error)" in result.stdout
    return take["findings"]


# cam01 is the reference
@pytest.mark.parametrize("faulty", ["cam02", "cam01"])
def test_offset_of_whole_frames_is_attributed_to_the_late_camera(tmp_path, faulty):
    found = timing_findings(tmp_path, faulty, "-output_ts_offset", "0.3")

    assert found == [
        {
            "camera_id": faulty,
            "type": "offset",
            "severity": "error",
            "start_s": 0.3,
            "end_s": 1.2,
            "value": 300.0,
        }
    ]
    matched = [row for row in read_alignment(tmp_path) if row["status"] == "matched"]
    assert {row["delta_s"] for row in matched} == {"0.0"}


def retimed(filters):
    options = ["-vf", f"settb=1/1000,{filters}", "-fps_mode", "passthrough"]
    return [*options, "-enc_time_base", "1/1000"]


def test_slower_rhythm_that_accumulates_is_drift_not_offset(tmp_path):
    # Frames every 110 ms, and late from the first one: the rhythm decides first
    [found] = timing_findings(tmp_path, "cam02", *retimed("setpts=PTS*1.1+0.3/TB"))

    assert (found["camera_id"], found["type"]) == ("cam02", "drift")
    assert (found["start_s"], found["end_s"]) == (0.3, 1.29)
    assert found["value"] == pytest.approx(100_000)  # ppm, positive when slower


@pytest.mark.parametrize(
    ("kept", "at", "start", "end"),
    [("gte(n,3)", "start", 0.0, 0.3), ("lt(n,7)", "end", 0.7, 1.0)],
)
def test_one_short_end_is_missing_coverage(tmp_path, kept, at, start, end):
    found = timing_findings(tmp_path, "cam03", *retimed(f"select='{kept}'"))

    assert found == [
        {
            "camera_id": "cam03",
            "type": "missing_coverage",
            "severity": "error",
            "start_s": start,
            "end_s": end,
            "value": None,
            "at": at,
        }
    ]


@pytest.mark.parametrize(
    ("first", "second", "kind", "value"),
    [
        ([], ["-output_ts_offset", "0.3"], "offset", 300.0),
        ([], retimed("select='lt(n,7)'"), "missing_coverage", None),
        # The longer camera comes second: the short one is still noticed
        (retimed("select='lt(n,7)'"), [], "missing_coverage", None),
    ],
)
def test_two_cameras_that_disagree_blame_neither(tmp_path, first, second, kind, value):
    write_inventory(
        tmp_path,
        cam01=make_video(tmp_path / "cam01.mp4", *first),
        cam02=make_video(tmp_path / "cam02.mp4", *second),
    )
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    assert f"take_a/cam01+cam02: {kind} (error)" in result.stdout
    [take] = read_report(tmp_path)["takes"]
    assert take["timing_limit"] == "two_cameras"
    [found] = take["findings"]
    assert (found["camera_id"], found["cameras"]) == (None, ["cam01", "cam02"])
    assert (found["type"], found["value"]) == (kind, value)


def test_one_usable_camera_cannot_be_compared(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 0, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert take["timing_limit"] == "fewer_than_two_cameras"
    assert take["findings"] == []


def test_camera_without_frames_is_not_a_timesync_fault(tmp_path):
    source = tmp_path / "source"
    videos = take_videos(source, cam01=[], cam02=[])
    write_inventory(tmp_path, **videos)
    write_timesync(source, {"cam01": 0, "cam02": 0}, start=3, end=13)
    videos["cam02"].unlink()
    run_build(tmp_path)

    result = run_temporal(tmp_path)

    assert result.returncode == 1, result.stderr
    [take] = read_report(tmp_path)["takes"]
    assert [camera["capture_limit"] for camera in take["cameras"]] == [None, None]
