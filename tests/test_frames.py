import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).parents[1]


def run_frames(tmp_path, command, env=None):
    return subprocess.run(
        [sys.executable, "-m", "src.frames", command]
        + ["--inventory", str(tmp_path / "inventory.csv")]
        + ["--output-dir", str(tmp_path / "results")],  # does not exist yet
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def run_build(tmp_path, env=None):
    return run_frames(tmp_path, "build", env)


def make_video(path, *options):
    """Encode one second of 10 fps H.264 with B-frames and a 1/1000 time base."""
    command = ["ffmpeg", "-v", "error", "-f", "lavfi"]
    command += ["-i", "testsrc=duration=1:size=320x240:rate=10", *options]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-bf", "2"]
    command += ["-video_track_timescale", "1000"] if path.suffix == ".mp4" else []
    subprocess.run([*command, str(path)], check=True)
    return path


def write_inventory(tmp_path, **videos):
    """List each video as one camera of take_a, with its current checksum."""
    lines = ["take_id,camera_id,uri,sha256"]
    for camera, video in videos.items():
        sha256 = hashlib.sha256(video.read_bytes()).hexdigest()
        lines.append(f"take_a,{camera},{video.as_posix()},{sha256}")
    (tmp_path / "inventory.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_frames(tmp_path):
    with (tmp_path / "results/frames.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_frames_are_listed_in_presentation_order(tmp_path):
    cam01 = make_video(tmp_path / "cam01.mp4")
    cam02 = make_video(tmp_path / "cam02.mp4", "-frames:v", "3")
    write_inventory(tmp_path, cam01=cam01, cam02=cam02)

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    rows = read_frames(tmp_path)
    assert list(rows[0].values()) == [
        "take_a", "cam01", cam01.as_posix(), "0", "0", "0", "1/1000", "0.0"
    ]  # fmt: skip
    assert list(rows[0]) == [
        "take_id", "camera_id", "uri", "stream_id",
        "frame_index", "pts", "time_base", "timestamp_s",
    ]  # fmt: skip
    assert [(row["camera_id"], row["frame_index"], row["pts"]) for row in rows] == [
        *(("cam01", str(index), str(index * 100)) for index in range(10)),
        ("cam02", "0", "0"),
        ("cam02", "1", "100"),
        ("cam02", "2", "200"),
    ]
    assert {row["time_base"] for row in rows} == {"1/1000"}


def test_stream_metadata_describes_the_decoded_stream(tmp_path):
    # The audio comes first, so the video is stream 1
    audio = ["-f", "lavfi", "-i", "sine=duration=1", "-map", "1:a", "-map", "0:v"]
    cam01 = make_video(tmp_path / "cam01.mp4", *audio)
    cam02 = make_video(tmp_path / "cam02.mp4")
    write_inventory(tmp_path, cam01=cam01, cam02=cam02)

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    streams = json.loads((tmp_path / "results/streams.json").read_bytes())
    assert streams[0] == {
        "take_id": "take_a",
        "camera_id": "cam01",
        "stream_id": 1,
        "container": "mov,mp4,m4a,3gp,3g2,mj2",
        "codec": "h264",
        "profile": "High",
        "pixel_format": "yuv420p",
        "width": 320,
        "height": 240,
        "avg_frame_rate": "10/1",
        "r_frame_rate": "10/1",
        "time_base": "1/1000",
        "start_pts": 0,
        "duration_s": 1.0,
        "declared_frames": 10,
        "has_b_frames": True,
    }
    assert [(entry["camera_id"], entry["stream_id"]) for entry in streams] == [
        ("cam01", 1),
        ("cam02", 0),
    ]
    assert {(row["camera_id"], row["stream_id"]) for row in read_frames(tmp_path)} == {
        ("cam01", "1"),
        ("cam02", "0"),
    }


def test_duration_falls_back_to_the_container(tmp_path):
    # Matroska declares a duration for the file, not for each stream
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mkv"))

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    [stream] = json.loads((tmp_path / "results/streams.json").read_bytes())
    assert stream["duration_s"] == 1.0
    assert run_check(tmp_path) == (0, [])


def timestamps(tmp_path):
    return [float(row["timestamp_s"]) for row in read_frames(tmp_path)]


def test_variable_frame_rate_keeps_its_gap(tmp_path):
    gap = ["-vf", "select='not(between(n,3,6))'", "-fps_mode", "passthrough"]
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4", *gap))

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    assert timestamps(tmp_path) == [0.0, 0.1, 0.2, 0.7, 0.8, 0.9]


def test_stream_start_offset_is_kept(tmp_path):
    late = ["-output_ts_offset", "1.5", "-frames:v", "3"]
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4", *late))

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    assert timestamps(tmp_path) == [1.5, 1.6, 1.7]
    [stream] = json.loads((tmp_path / "results/streams.json").read_bytes())
    assert stream["start_pts"] == 1500


def missing_file(tmp_path):
    video = make_video(tmp_path / "bad.mp4")
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))
    video.unlink()


def changed_file(tmp_path):
    video = make_video(tmp_path / "bad.mp4")
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))
    video.write_bytes(video.read_bytes() + b"x")


def not_a_video(tmp_path):
    video = tmp_path / "bad.mp4"
    video.write_text("not a video")
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))


# Long, and with the index in front: damage near the end leaves the first frame intact
LONG = ["-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=10", "-map", "1:v"]
LONG += ["-movflags", "+faststart"]


def truncated_file(tmp_path):
    video = make_video(tmp_path / "bad.mp4", *LONG)
    video.write_bytes(video.read_bytes()[: video.stat().st_size * 3 // 4])
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))


def no_pts(tmp_path):
    video = make_video(tmp_path / "bad.h264")
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))


def overwritten_data(tmp_path):
    video = make_video(tmp_path / "bad.mp4", *LONG)
    data = bytearray(video.read_bytes())
    middle = len(data) * 2 // 3
    data[middle : middle + 2000] = b"\xff" * 2000
    video.write_bytes(data)
    write_inventory(tmp_path, bad=video, good=make_video(tmp_path / "good.mp4"))


# Which of the two shows up can depend on the number of decoder threads
DECODING = ("decode_error", "frame_count_mismatch")


@pytest.mark.parametrize(
    ("make_samples", "reasons", "fewest", "most"),
    [
        (missing_file, ["missing_file"], 0, 0),
        (changed_file, ["checksum_mismatch"], 0, 0),
        (not_a_video, ["unreadable"], 0, 0),
        (truncated_file, DECODING, 1, 59),
        (overwritten_data, DECODING, 1, 59),
        (no_pts, ["missing_pts"], 10, 10),
    ],
)
def test_bad_sample_is_reported_and_the_build_goes_on(
    tmp_path, make_samples, reasons, fewest, most
):
    make_samples(tmp_path)
    sheets = tmp_path / "results/contact_sheets"
    sheets.mkdir(parents=True)
    (sheets / "take_a_bad.jpg").write_bytes(b"from an earlier run")

    result = run_build(tmp_path)

    assert result.returncode == 1
    assert result.stderr == ""
    report = json.loads((tmp_path / "results/frames_report.json").read_bytes())
    [error] = report.pop("errors")
    assert report == {"passed": 1, "failed": 1}
    assert list(error) == ["take_id", "camera_id", "reason", "detail", "decoded_frames"]
    assert (error["take_id"], error["camera_id"]) == ("take_a", "bad")
    assert error["reason"] in reasons
    assert "bad." in error["detail"]
    assert fewest <= error["decoded_frames"] <= most

    rows = read_frames(tmp_path)
    good = [row["pts"] for row in rows if row["camera_id"] == "good"]
    assert good == [str(index * 100) for index in range(10)]
    bad = [row["frame_index"] for row in rows if row["camera_id"] == "bad"]
    assert bad == [str(index) for index in range(error["decoded_frames"])]

    # A sample that was never decoded has no stream metadata
    streams = json.loads((tmp_path / "results/streams.json").read_bytes())
    assert [stream["camera_id"] for stream in streams] == (["bad"] if most else []) + [
        "good"
    ]
    # A sheet from an earlier run does not outlive the frames it showed
    names = ["take_a_bad.jpg"] * bool(most) + ["take_a_good.jpg"]
    assert sorted(path.name for path in sheets.iterdir()) == names
    for name in names:
        assert (sheets / name).read_bytes().startswith(b"\xff\xd8")


def test_corrupt_frame_is_reported_though_every_frame_is_decoded(tmp_path):
    video = make_video(tmp_path / "bad.mp4", *LONG)
    command = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json"]
    command += ["-show_entries", "packet=pts,pos,size", str(video)]
    packets = json.loads(subprocess.check_output(command))["packets"]
    [packet] = [packet for packet in packets if packet["pts"] == 2000]  # frame 20
    middle = int(packet["pos"]) + int(packet["size"]) // 2
    data = bytearray(video.read_bytes())
    data[middle : middle + 20] = b"\xff" * 20
    video.write_bytes(data)
    write_inventory(tmp_path, bad=video)

    result = run_build(tmp_path)

    # As many frames as declared, all with their PTS: only the damage is left to report
    [stream] = json.loads((tmp_path / "results/streams.json").read_bytes())
    assert stream["declared_frames"] == 60
    pts = [row["pts"] for row in read_frames(tmp_path)]
    assert pts == [str(index * 100) for index in range(60)]
    assert result.returncode == 1
    report = json.loads((tmp_path / "results/frames_report.json").read_bytes())
    [error] = report["errors"]
    assert (error["reason"], error["decoded_frames"]) == ("decode_error", 60)
    assert "1 of 60 frames" in error["detail"]
    assert "first is frame 20" in error["detail"]


def test_frames_without_pts_have_empty_times(tmp_path):
    no_pts(tmp_path)

    run_build(tmp_path)

    rows = [row for row in read_frames(tmp_path) if row["camera_id"] == "bad"]
    assert [(row["frame_index"], row["pts"], row["timestamp_s"]) for row in rows] == [
        (str(index), "", "") for index in range(10)
    ]


# Frame n is plain grey with luma 60 + 4n, so a picture tells which frame it shows
GREY = ["-f", "lavfi", "-i", "color=black:duration=4:size=320x240:rate=10"]
GREY += ["-map", "1:v", "-vf"]
GREY_FILTER = "geq=lum='60+4*N':cb=128:cr=128"


def frames_on_sheet(tmp_path, camera):
    """Return the GREY frame number of each picture on a sheet, in reading order."""
    data = (tmp_path / f"results/contact_sheets/take_a_{camera}.jpg").read_bytes()
    assert data.startswith(b"\xff\xd8")  # JPEG
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    _, _, boxes, _ = cv2.connectedComponentsWithStats((image > 30).astype(np.uint8))
    pictures = [box for box in boxes[1:] if box[4] > 10_000]  # not the label text
    return [
        round((int(image[y + h // 2, x + w // 2]) * 219 / 255 + 16 - 60) / 4)
        for x, y, w, h, _ in sorted(pictures, key=lambda box: (box[1], box[0]))
    ]


def test_contact_sheet_shows_one_frame_per_second_of_presentation_time(tmp_path):
    # Starts at 1.5 s and has no frame between 2.6 s and 4.3 s
    gap = [f"{GREY_FILTER},select='not(between(n,12,27))'", "-fps_mode", "passthrough"]
    video = make_video(
        tmp_path / "cam01.mp4", *GREY, *gap, "-output_ts_offset", "1.5"
    )
    write_inventory(tmp_path, cám01=video)  # cv2.imwrite cannot write such a name

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    assert frames_on_sheet(tmp_path, "cám01") == [0, 10, 28, 30]


def test_contact_sheet_without_pts_shows_only_the_first_frame(tmp_path):
    video = make_video(tmp_path / "cam01.h264", *GREY, GREY_FILTER)
    write_inventory(tmp_path, cam01=video)

    run_build(tmp_path)

    assert frames_on_sheet(tmp_path, "cam01") == [0]


def test_unwritable_contact_sheet_is_reported(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    (tmp_path / "results/contact_sheets/take_a_cam01.jpg").mkdir(parents=True)

    result = run_build(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert error.startswith("Cannot write ") and "take_a_cam01.jpg" in error


def test_good_samples_give_an_empty_report(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))

    result = run_build(tmp_path)

    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "results/frames_report.json").read_bytes())
    assert report == {"passed": 1, "failed": 0, "errors": []}


def test_malformed_inventory_stops_the_build(tmp_path):
    (tmp_path / "inventory.csv").write_text("take_id,camera_id,uri\nt,c,a\n")

    result = run_build(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "columns" in error


def test_samples_sharing_a_contact_sheet_name_stop_the_build(tmp_path):
    video = make_video(tmp_path / "video.mp4")
    sha256 = hashlib.sha256(video.read_bytes()).hexdigest()
    lines = ["take_id,camera_id,uri,sha256"]
    # Windows file names ignore case
    for sample in ("a_b,c", "other,c", "A,b_c"):
        lines.append(f"{sample},{video.as_posix()},{sha256}")
    (tmp_path / "inventory.csv").write_text("\n".join(lines) + "\n")

    result = run_build(tmp_path)

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "a_b/c" in error and "A/b_c" in error
    assert "video.mp4" not in result.stdout  # nothing was decoded
    assert list((tmp_path / "results").iterdir()) == []


def test_missing_tools_stop_the_build(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))

    result = run_build(tmp_path, env={**os.environ, "PATH": str(tmp_path)})

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "Missing ffmpeg, ffprobe" in error


def test_benchmark_compares_three_modes_on_the_first_camera_of_each_take(tmp_path):
    late = ["-output_ts_offset", "1.5", "-frames:v", "3"]
    first = make_video(tmp_path / "first.mp4")
    write_inventory(tmp_path, cam02=first, cam01=make_video(tmp_path / "o.mp4", *late))
    inventory = tmp_path / "inventory.csv"
    other_take = inventory.read_text(encoding="utf-8").splitlines()[2]
    with inventory.open("a", encoding="utf-8") as file:
        file.write(other_take.replace("take_a", "take_b") + "\n")

    result = run_frames(tmp_path, "benchmark")

    assert result.returncode == 0, result.stderr
    entries = json.loads((tmp_path / "results/benchmark.json").read_bytes())
    modes = ["pyav_single_thread", "pyav_multi_thread", "opencv"]
    assert [
        (entry["take_id"], entry["camera_id"], entry["mode"], entry["frames"])
        for entry in entries
    ] == [
        *(("take_a", "cam02", mode, 10) for mode in modes),
        *(("take_b", "cam01", mode, 3) for mode in modes),
    ]
    for entry in entries[:3]:
        assert entry["first_timestamp_s"] == 0
        assert entry["last_timestamp_s"] == pytest.approx(0.9)
    for entry in entries[3:5]:  # OpenCV drops the start offset
        assert entry["first_timestamp_s"] == 1.5
    for entry in entries:
        assert {"decode_s", "peak_rss_bytes"} <= entry.keys()


def test_failed_measurement_stops_the_benchmark(tmp_path):
    truncated_file(tmp_path)
    write_inventory(tmp_path, bad=tmp_path / "bad.mp4")

    result = run_frames(tmp_path, "benchmark")

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert error.startswith("take_a/bad: pyav_single_thread failed: ")
    assert list((tmp_path / "results").iterdir()) == []


def build_two_samples(tmp_path):
    videos = {camera: make_video(tmp_path / f"{camera}.mp4") for camera in ("a", "b")}
    write_inventory(tmp_path, **videos)
    result = run_build(tmp_path)
    assert result.returncode == 0, result.stderr


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


def run_check(tmp_path):
    """Return the exit code and the lines about samples, in order."""
    result = run_frames(tmp_path, "check")
    assert result.stderr == ""
    lines = result.stdout.splitlines()
    return result.returncode, [line for line in lines if line.startswith("take_")]


def test_check_accepts_untouched_artifacts(tmp_path):
    late = ["-output_ts_offset", "1.5", "-frames:v", "3"]
    gap = ["-vf", "select='not(between(n,3,6))'", "-fps_mode", "passthrough"]
    write_inventory(
        tmp_path,
        plain=make_video(tmp_path / "plain.mp4"),
        late=make_video(tmp_path / "late.mp4", *late),
        gap=make_video(tmp_path / "gap.mp4", *gap),
    )
    run_build(tmp_path)

    assert run_check(tmp_path) == (0, [])


def test_check_finds_a_changed_pts(tmp_path):
    build_two_samples(tmp_path)
    edit(tmp_path / "results/frames.csv", "b.mp4,0,3,300,", "b.mp4,0,3,301,")

    code, [problem] = run_check(tmp_path)

    assert code == 1
    assert problem.startswith("take_a/b: ")
    assert "pts" in problem and "301" in problem and "300" in problem


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (None, ["9 frames", "10"]),
        ("b.mp4,0,3,,1/1000,0.3", ["pts", "300"]),
        ("b.mp4,0,3,300,1/1000,0.31", ["timestamp_s", "0.31"]),
        ("b.mp4,0,3,300,1/999,0.3", ["time_base", "1/999"]),
        ("b.mp4,0,4,300,1/1000,0.3", ["frame_index", "4"]),
        ("b.mp4,1,3,300,1/1000,0.3", ["stream_id", "1"]),
        ("other.mp4,0,3,300,1/1000,0.3", ["uri", "other.mp4"]),
    ],
)
def test_check_finds_a_changed_or_deleted_row(tmp_path, new, expected):
    build_two_samples(tmp_path)
    old = "b.mp4,0,3,300,1/1000,0.3"
    if new is None:
        old, new = f"take_a,b,{tmp_path.as_posix()}/{old}\n", ""
    edit(tmp_path / "results/frames.csv", old, new)

    code, [problem] = run_check(tmp_path)

    assert code == 1
    assert problem.startswith("take_a/b: ")
    assert all(text in problem for text in expected), problem


@pytest.mark.parametrize(
    ("key", "value"), [("time_base", "1/999"), ("duration_s", 1.001)]
)
def test_check_finds_changed_stream_metadata(tmp_path, key, value):
    build_two_samples(tmp_path)
    path = tmp_path / "results/streams.json"
    streams = json.loads(path.read_bytes())
    streams[1][key] = value
    path.write_text(json.dumps(streams), encoding="utf-8")

    code, [problem] = run_check(tmp_path)

    assert code == 1
    assert problem.startswith("take_a/b: ")
    assert key in problem and str(value) in problem


@pytest.mark.parametrize("make_samples", [missing_file, truncated_file, no_pts])
def test_check_only_needs_bad_samples_to_be_reported(tmp_path, make_samples):
    make_samples(tmp_path)
    run_build(tmp_path)

    assert run_check(tmp_path) == (0, [])


@pytest.mark.parametrize(
    ("make_samples", "expected"),
    [(missing_file, "neither"), (no_pts, "10 frames without PTS")],
)
def test_check_finds_an_unreported_bad_sample(tmp_path, make_samples, expected):
    make_samples(tmp_path)
    run_build(tmp_path)
    report = tmp_path / "results/frames_report.json"
    report.write_text('{"passed": 1, "failed": 0, "errors": []}')

    code, [problem] = run_check(tmp_path)

    assert code == 1
    assert problem.startswith("take_a/bad: ")
    assert expected in problem


def test_check_goes_on_after_each_bad_sample(tmp_path):
    build_two_samples(tmp_path)
    (tmp_path / "a.mp4").unlink()
    edit(tmp_path / "results/frames.csv", "b.mp4,0,3,300,", "b.mp4,0,3,301,")

    code, [missing, changed] = run_check(tmp_path)

    assert code == 1
    assert missing.startswith("take_a/a: ") and "a.mp4" in missing
    assert changed.startswith("take_a/b: ") and "301" in changed


def test_check_compares_the_samples_with_the_inventory(tmp_path):
    build_two_samples(tmp_path)
    (tmp_path / "results/frames_report.json").write_text(
        '{"errors": [{"take_id": "take_a", "camera_id": "reported"}]}'
    )
    # The artifacts now list b, which the inventory does not, and lack c
    edit(tmp_path / "inventory.csv", "take_a,b,", "take_a,c,")

    code, problems = run_check(tmp_path)

    assert code == 1
    assert [problem.partition(": ")[0] for problem in problems] == [
        "take_a/c",
        "take_a/b",
        "take_a/reported",
    ]


@pytest.mark.parametrize(
    ("artifact", "content"),
    [
        ("frames.csv", None),
        ("streams.json", None),
        ("frames_report.json", None),
        ("frames.csv", ""),
        ("frames.csv", "take_id,camera_id\ntake_a,a\n"),
        ("frames.csv", "HEADERtake_a,a\n"),
        ("frames.csv", "HEADERtake_a,a,a.mp4,0,0,0.5,1/1000,0.0\n"),
        ("frames.csv", "HEADERtake_a,a,a.mp4,0,0,0,1/1000,zero\n"),
        ("streams.json", "[{"),
        ("streams.json", "{}"),
        ("streams.json", "[1]"),
        ("streams.json", '[{"take_id": "take_a"}]'),
        ("streams.json", '[{"take_id": "take_a", "camera_id": []}]'),
        ("frames_report.json", "[]"),
        ("frames_report.json", "{}"),
        ("frames_report.json", '{"errors": null}'),
    ],
)
def test_check_stops_at_a_missing_or_malformed_artifact(tmp_path, artifact, content):
    build_two_samples(tmp_path)
    path = tmp_path / "results" / artifact
    if content is None:
        path.unlink()
    else:
        header = path.read_text(encoding="utf-8").splitlines()[0] + "\n"
        path.write_text(content.replace("HEADER", header))

    result = run_frames(tmp_path, "check")

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert artifact in error
