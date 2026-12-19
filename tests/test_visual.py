import csv
import json
import subprocess
import sys

import cv2
import pytest
import yaml

from test_frames import ROOT, make_video, run_build, write_inventory


def run_visual(tmp_path, *options):
    # The painted videos are made for these, not for the locked configs/visual.yaml.
    config = tmp_path / "test_thresholds.yaml"
    config.write_text(
        "underexposed_threshold: 40\noverexposed_threshold: 215\n"
        "blur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        encoding="utf-8",
    )
    return subprocess.run(
        [sys.executable, "-m", "src.visual", "build", "--config", str(config)]
        + ["--inventory", str(tmp_path / "inventory.csv")]
        + ["--output-dir", str(tmp_path / "results"), *options],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def read_report(tmp_path):
    return json.loads((tmp_path / "results/visual_report.json").read_bytes())


def read_scores(tmp_path):
    path = tmp_path / "results/visual_scores.csv"
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_clean_video_passes_and_every_frame_is_scored(tmp_path):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    run_build(tmp_path)

    result = run_visual(tmp_path)

    assert result.returncode == 0, result.stderr
    report = read_report(tmp_path)
    assert report["takes"][0]["cameras"][0].pop("usual_sharpness") > 0
    assert report == {
        "thresholds": yaml.safe_load((tmp_path / "test_thresholds.yaml").read_bytes()),
        "takes": [
            {
                "take_id": "take_a",
                "cameras": [{"camera_id": "cam01", "verdict": "pass"}],
                "findings": [],
            }
        ]
    }
    rows = read_scores(tmp_path)
    assert list(rows[0]) == [
        "take_id", "camera_id", "frame_index", "timestamp_s",
        "brightness", "black_ratio", "clipped_ratio", "sharpness", "occlusion",
    ]  # fmt: skip
    assert [(row["frame_index"], row["timestamp_s"]) for row in rows] == [
        (str(index), str(index / 10)) for index in range(10)
    ]


def shade(color):
    """geq expression of a flat color, with a faint checkerboard to have texture."""
    level = {"black": 0, "gray": 128, "white": 255}.get(color)
    level = int(color[-2:], 16) if level is None else level
    # Black and white stay flat: they are frames without information
    # At least 2 levels, or rounding in the codec takes the texture of dark frames away
    contrast = 0 if level in (0, 255) else max(level / 10, 2)
    return checker(contrast=contrast, level=level)


def make_painted_video(path, *paints, rate=10):
    """Two seconds of mid gray; each paint (color, first, last) fills those frames."""
    lum = shade("gray")
    for color, first, last in paints:
        lum = f"if(between(N,{first},{last}),{shade(color)},{lum})"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi"]
    command += ["-i", f"color=gray:duration=2:size=320x240:rate={rate}"]
    command += ["-vf", f"format=gray,geq=lum='{lum}'", "-c:v", "libx264", "-qp", "0"]
    command += ["-pix_fmt", "yuv420p", "-video_track_timescale", "1000", str(path)]
    subprocess.run(command, check=True)
    return path


def build_visual(tmp_path, video, *options):
    write_inventory(tmp_path, cam01=video)
    run_build(tmp_path)
    return run_visual(tmp_path, *options)


def read_take(tmp_path):
    """Return the verdict of the only camera and the findings."""
    [take] = read_report(tmp_path)["takes"]
    [camera] = take["cameras"]
    return camera["verdict"], take["findings"]


def intervals(findings):
    return [(f["type"], f["severity"], f["start_s"], f["end_s"]) for f in findings]


def test_dark_and_bright_intervals_are_suspicions_to_review(tmp_path):
    video = make_painted_video(
        tmp_path / "cam01.mp4", ("0x141414", 3, 5), ("0xE6E6E6", 12, 19)
    )

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    verdict, findings = read_take(tmp_path)
    assert verdict == "review"
    assert intervals(findings) == [
        ("underexposed", "suspicion", 0.3, 0.6),
        # Up to the end of the video: one step after the last frame
        ("overexposed", "suspicion", 1.2, 2.0),
    ]
    dark, bright = findings
    assert set(dark) == {"camera_id", "type", "severity", "start_s", "end_s", "value"}
    assert dark["camera_id"] == "cam01"
    assert dark["value"] == pytest.approx(20, abs=2)
    assert bright["value"] == pytest.approx(230, abs=2)
    assert "take_a/cam01: underexposed (suspicion)" in result.stdout
    rows = read_scores(tmp_path)
    assert float(rows[4]["brightness"]) == pytest.approx(20, abs=2)
    assert float(rows[0]["brightness"]) == pytest.approx(128, abs=2)


def test_value_is_the_worst_score_in_the_interval(tmp_path):
    video = make_painted_video(
        tmp_path / "cam01.mp4",
        ("0x1E1E1E", 3, 3),
        ("0x0A0A0A", 4, 4),
        ("0x141414", 5, 5),
    )

    build_visual(tmp_path, video)

    _, [finding] = read_take(tmp_path)
    assert finding["value"] == pytest.approx(10, abs=2)


@pytest.mark.parametrize(
    ("color", "kind", "ratio"),
    [("black", "underexposed", "black_ratio"), ("white", "overexposed", "clipped_ratio")],
)
def test_frames_without_information_are_errors(tmp_path, color, kind, ratio):
    video = make_painted_video(tmp_path / "cam01.mp4", (color, 3, 5))

    result = build_visual(tmp_path, video)

    assert result.returncode == 1
    assert result.stderr == ""
    verdict, findings = read_take(tmp_path)
    assert verdict == "fail"
    assert intervals(findings) == [
        (kind, "error", 0.3, 0.6),
        ("blur", "suspicion", 0.3, 0.6),
    ]
    assert float(read_scores(tmp_path)[4][ratio]) == 1.0


def test_near_intervals_are_merged_and_then_short_ones_are_dropped(tmp_path):
    dark = "0x141414"
    video = make_painted_video(
        tmp_path / "cam01.mp4",
        # At 20 fps one frame is 0.05 s. 3 clean frames between: merged (0.15 s)
        (dark, 2, 2),
        (dark, 6, 6),
        # 4 clean frames between: 0.2 s apart is not below 0.2 s
        (dark, 20, 21),
        (dark, 26, 27),
        # One frame alone is shorter than 0.1 s, even when black
        ("black", 35, 35),
        rate=20,
    )

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    verdict, findings = read_take(tmp_path)
    assert verdict == "review"
    assert [(f["start_s"], f["end_s"]) for f in findings] == [
        (0.1, 0.35),
        (1.0, 1.1),
        (1.3, 1.4),
    ]


def make_corrupt_video(path):
    """Damage frame 20 so that it still decodes, without an error."""
    video = make_video(
        path, "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=10",
        "-map", "1:v", "-movflags", "+faststart",
    )  # fmt: skip
    command = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json"]
    command += ["-show_entries", "packet=pts,pos,size", str(video)]
    packets = json.loads(subprocess.check_output(command))["packets"]
    [packet] = [packet for packet in packets if packet["pts"] == 2000]
    middle = int(packet["pos"]) + int(packet["size"]) // 2
    data = bytearray(video.read_bytes())
    data[middle : middle + 20] = b"\xff" * 20
    video.write_bytes(data)
    return video


def test_broken_and_missing_samples_never_pass_and_the_rest_are_scored(tmp_path):
    gone = make_video(tmp_path / "gone.mp4")
    write_inventory(
        tmp_path,
        gone=gone,
        bad=make_corrupt_video(tmp_path / "bad.mp4"),
        good=make_video(tmp_path / "good.mp4"),
    )
    gone.unlink()
    run_build(tmp_path)

    result = run_visual(tmp_path)

    assert result.returncode == 1
    assert result.stderr == ""
    [take] = read_report(tmp_path)["takes"]
    gone, bad, good = take["cameras"]
    assert (gone["verdict"], bad["verdict"], good["verdict"]) == (None, None, "pass")
    assert "missing_file" in gone["decode_error"]
    assert "decode_error" in bad["decode_error"]
    assert "decode_error" not in good
    assert "take_a/gone: decode_error:" in result.stdout
    assert len([row for row in read_scores(tmp_path) if row["camera_id"] == "good"]) == 10


def test_error_finding_fails_a_sample_that_was_not_fully_decoded(tmp_path):
    write_inventory(
        tmp_path, cam01=make_painted_video(tmp_path / "cam01.mp4", ("black", 3, 5))
    )
    run_build(tmp_path)
    manifest = tmp_path / "results/frames.csv"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    manifest.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")

    result = run_visual(tmp_path)

    assert result.returncode == 1
    [take] = read_report(tmp_path)["takes"]
    [camera] = take["cameras"]
    assert camera["verdict"] == "fail"
    assert "20 of 19 frames" in camera["decode_error"]


def test_thresholds_come_from_the_config(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "underexposed_threshold: 10\noverexposed_threshold: 100\nblur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        encoding="utf-8",
    )
    video = make_painted_video(tmp_path / "cam01.mp4", ("0x141414", 3, 5))

    build_visual(tmp_path, video, "--config", str(config))

    _, findings = read_take(tmp_path)
    # The dark frames (20) pass the low threshold; mid gray (128) is now too bright
    assert [finding["type"] for finding in findings] == ["overexposed", "overexposed"]


@pytest.mark.parametrize(
    "content",
    [
        None,
        "underexposed_threshold: 40\nblur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        "underexposed_threshold: 40\noverexposed_threshold: high\nblur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        "underexposed_threshold: 40\noverexposed_threshold: 300\nblur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        "underexposed_threshold: 40\noverexposed_threshold: 215\n",
        "underexposed_threshold: 40\noverexposed_threshold: 215\nblur_threshold: 0.4\n",
        "underexposed_threshold: 40\noverexposed_threshold: 215\nblur_threshold: 0.4\n"
        "occlusion_threshold: 1\n",
        "underexposed_threshold: 40\noverexposed_threshold: 215\nblur_threshold: 1\n",
        "underexposed_threshold: [\n",
    ],
)
def test_missing_or_invalid_config_stops_the_build(tmp_path, content):
    config = tmp_path / "config.yaml"
    if content is not None:
        config.write_text(content, encoding="utf-8")
    video = make_video(tmp_path / "cam01.mp4")

    result = build_visual(tmp_path, video, "--config", str(config))

    assert result.returncode == 1
    assert str(config) in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "results/visual_report.json").exists()


@pytest.mark.parametrize("name", ["frames.csv", "frames_report.json"])
@pytest.mark.parametrize("content", [None, "wrong\n"])
def test_missing_or_malformed_frame_manifest_stops_the_build(tmp_path, name, content):
    write_inventory(tmp_path, cam01=make_video(tmp_path / "cam01.mp4"))
    run_build(tmp_path)
    path = tmp_path / "results" / name
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")

    result = run_visual(tmp_path)

    assert result.returncode == 1
    assert name in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "results/visual_report.json").exists()


def test_build_takes_no_label_path(tmp_path):
    result = run_visual(tmp_path, "--labels-dir", str(tmp_path))

    assert result.returncode == 2
    assert "unrecognized arguments" in result.stderr


def sheet_path(tmp_path):
    return tmp_path / "results/visual_contact_sheets/take_a.jpg"


def read_cells(tmp_path):
    """Return the gray level of each thumbnail on the sheet, row by row."""
    sheet = cv2.imread(str(sheet_path(tmp_path)), cv2.IMREAD_GRAYSCALE)
    return [
        # The 4:3 picture sits between two black bars of 40 pixels
        float(sheet[top : top + 180, left + 40 : left + 280].mean())
        for top in range(0, sheet.shape[0], 208)
        for left in range(0, sheet.shape[1], 320)
    ]


def test_sheet_shows_first_middle_and_last_frame_of_each_finding(tmp_path):
    video = make_painted_video(
        tmp_path / "cam01.mp4",
        ("0x0A0A0A", 3, 3),
        ("0x1E1E1E", 4, 4),
        ("0x141414", 5, 5),
        ("0xE6E6E6", 12, 16),
    )

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    # One row of three cells per finding
    cells = read_cells(tmp_path)
    assert cells == pytest.approx([10, 30, 20, 230, 230, 230], abs=3)


@pytest.mark.parametrize("last", [3, 4])
def test_finding_of_one_or_two_frames_is_shown(tmp_path, last):
    video = make_painted_video(tmp_path / "cam01.mp4", ("0x141414", 3, last))

    build_visual(tmp_path, video)

    # First, middle and last are the same frames repeated
    assert read_cells(tmp_path) == pytest.approx([20, 20, 20], abs=3)


def test_sheet_is_removed_when_findings_are_gone_and_m01_sheet_is_kept(tmp_path):
    video = make_painted_video(tmp_path / "cam01.mp4", ("0x141414", 3, 5))
    build_visual(tmp_path, video)
    first_sheet = tmp_path / "results/contact_sheets/take_a_cam01.jpg"
    original = first_sheet.read_bytes()
    assert sheet_path(tmp_path).exists()

    config = tmp_path / "config.yaml"
    config.write_text(
        "underexposed_threshold: 10\noverexposed_threshold: 200\nblur_threshold: 0.4\nocclusion_threshold: 0.2\n",
        encoding="utf-8",
    )
    result = run_visual(tmp_path, "--config", str(config))

    assert result.returncode == 0, result.stderr
    assert not sheet_path(tmp_path).exists()
    assert first_sheet.read_bytes() == original


def checker(cell=4, contrast=60, level=128):
    """A still, sharp checkerboard; geq expression of its gray level."""
    return f"{level}+{contrast}*(2*mod(floor(X/{cell})+floor(Y/{cell}),2)-1)"


def make_textured_video(path, *filters, lum=checker()):
    """Two seconds of a still pattern at 10 fps, then the filters."""
    command = ["ffmpeg", "-v", "error", "-f", "lavfi"]
    command += ["-i", "color=gray:duration=2:size=320x240:rate=10"]
    command += ["-vf", ",".join([f"format=gray,geq=lum='{lum}'", *filters])]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    command += ["-video_track_timescale", "1000", str(path)]
    subprocess.run(command, check=True)
    return path


def during(first, last):
    return f"enable='between(n,{first},{last})'"


def test_gaussian_and_motion_blur_intervals_are_blur_suspicions(tmp_path):
    video = make_textured_video(
        tmp_path / "cam01.mp4",
        f"gblur=sigma=2:{during(3, 5)}",
        f"dblur=angle=0:radius=10:{during(12, 14)}",
    )

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    verdict, findings = read_take(tmp_path)
    assert verdict == "review"
    assert intervals(findings) == [
        ("blur", "suspicion", 0.3, 0.6),
        ("blur", "suspicion", 1.2, 1.5),
    ]
    rows = read_scores(tmp_path)
    assert float(rows[0]["sharpness"]) == pytest.approx(1, abs=0.1)
    assert findings[0]["value"] == pytest.approx(float(rows[4]["sharpness"]), rel=0.1)
    assert findings[0]["value"] < 0.2
    [camera] = read_report(tmp_path)["takes"][0]["cameras"]
    assert camera["usual_sharpness"] > 0


@pytest.mark.parametrize(
    ("lum", "filters"),
    [
        # Dark from 0.5 s on, but as sharp as before
        (checker(), [f"lutyuv=y=val*0.25:{during(5, 8)}"]),
        # A few faint lines on a plain surface, the same throughout
        ("128+12*lt(mod(X,80),2)", []),
        # An object with a soft edge over half of the picture
        (checker(), [f"drawbox=w=iw/2:color=0x282828:t=fill:{during(5, 8)}"]),
    ],
    ids=["dark", "low texture", "partly covered"],
)
def test_sharp_pictures_are_not_blur(tmp_path, lum, filters):
    video = make_textured_video(tmp_path / "cam01.mp4", *filters, lum=lum)

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    _, findings = read_take(tmp_path)
    assert "blur" not in [finding["type"] for finding in findings]


@pytest.mark.parametrize(
    ("lum", "expected"),
    # Flat mid gray has nothing to report; flat black is still certainly lost
    [("128", None), ("0", "fail")],
    ids=["gray", "black"],
)
def test_video_without_texture_never_passes(tmp_path, lum, expected):
    video = make_textured_video(tmp_path / "cam01.mp4", lum=lum)

    result = build_visual(tmp_path, video)

    assert result.returncode == 1
    assert result.stderr == ""
    [camera] = read_report(tmp_path)["takes"][0]["cameras"]
    assert (camera["verdict"], camera["usual_sharpness"]) == (expected, 0)
    assert "texture" in camera["texture_error"]
    assert "take_a/cam01: texture_error:" in result.stdout
    assert {row["sharpness"] for row in read_scores(tmp_path)} == {""}


@pytest.mark.parametrize(
    "second_pass",
    [
        "raise av.error.InvalidDataError(1, 'broken')",
        "raise OSError(5, 'input/output error')",
        # Ends before the frames of the finding
        "yield from itertools.islice(decode(uri), 4)",
    ],
    ids=["av error", "io error", "fewer frames"],
)
def test_failing_contact_sheet_pass_is_recorded_and_the_rest_is_written(
    tmp_path, second_pass
):
    write_inventory(
        tmp_path,
        cam01=make_painted_video(tmp_path / "cam01.mp4", ("0x141414", 3, 5)),
        cam02=make_painted_video(tmp_path / "cam02.mp4"),
    )
    run_build(tmp_path)
    # The real command, with only the decoder of the contact sheet replaced
    code = f"""
import itertools, av
from src import contact_sheet, visual

decode = contact_sheet.decode_frames

def broken(uri):
    if "cam01" in uri:
        {second_pass}
    else:
        yield from decode(uri)

contact_sheet.decode_frames = broken
visual.main()
"""

    result = subprocess.run(
        [sys.executable, "-c", code, "build"]
        + ["--inventory", str(tmp_path / "inventory.csv")]
        + ["--output-dir", str(tmp_path / "results")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert result.stderr == ""
    [take] = read_report(tmp_path)["takes"]
    broken, good = take["cameras"]
    assert broken["verdict"] == "review" and broken["sheet_error"]
    assert good["verdict"] == "pass" and "sheet_error" not in good
    assert [f["type"] for f in take["findings"]] == ["underexposed"]
    assert len(read_scores(tmp_path)) == 40
    assert "take_a/cam01: sheet_error:" in result.stdout
    assert not sheet_path(tmp_path).exists()


def test_covered_part_of_the_picture_is_an_occlusion_suspicion(tmp_path):
    video = make_textured_video(
        tmp_path / "cam01.mp4",
        f"drawbox=w=iw/2:color=0x282828:t=fill:{during(5, 8)}",
        # Strong pattern on top, faint below, so which half is textured is not noise
        lum=checker(contrast="if(lt(Y,120),60,10)"),
    )

    result = build_visual(tmp_path, video)

    assert result.returncode == 0, result.stderr
    verdict, findings = read_take(tmp_path)
    assert verdict == "review"
    assert intervals(findings) == [("occlusion", "suspicion", 0.5, 0.9)]
    # Half of the blocks lost their texture
    assert findings[0]["value"] == pytest.approx(0.5, abs=0.07)
    rows = read_scores(tmp_path)
    assert float(rows[0]["occlusion"]) == 0
    assert float(rows[6]["occlusion"]) == pytest.approx(0.5, abs=0.07)


@pytest.mark.parametrize(
    ("level", "painted", "expected"),
    [
        # The whole picture is blurred: every block loses its texture
        (128, f"gblur=sigma=4:{during(5, 8)}", [("blur", "suspicion")]),
        # A sharp part is left, but the frame is too bright
        (
            180,
            f"drawbox=w=iw/2:color=white:t=fill:{during(5, 8)}",
            [("overexposed", "suspicion")],
        ),
        # A covered lens is blur, and underexposed when dark
        (
            128,
            f"drawbox=color=black:t=fill:{during(5, 8)}",
            [("underexposed", "error"), ("blur", "suspicion")],
        ),
    ],
    ids=["blurred", "overexposed", "lens covered"],
)
def test_frames_of_another_fault_are_not_occlusion(tmp_path, level, painted, expected):
    video = make_textured_video(
        tmp_path / "cam01.mp4", painted, lum=checker(level=level)
    )

    build_visual(tmp_path, video)

    _, findings = read_take(tmp_path)
    assert intervals(findings) == [(*found, 0.5, 0.9) for found in expected]
    # The score itself is high; only the finding is left out
    assert float(read_scores(tmp_path)[6]["occlusion"]) > 0.2
