import csv
import gzip
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
TAKES = {"take_a": ["cam01", "cam02", "cam03"], "take_b": ["cam01", "cam02"]}


def run_inventory(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "src.inventory", *map(str, args)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def subset(tmp_path):
    """A source laid out like Ego-Exo4D, with the config selecting all its videos."""
    source = tmp_path / "source"
    takes, manifest = [], ["path,md5"]
    for take, cameras in TAKES.items():
        videos = {}
        for number, camera in enumerate(cameras):
            relative = f"frame_aligned_videos/{camera}.mp4"
            video = source / "takes" / take / relative
            video.parent.mkdir(parents=True, exist_ok=True)
            # A different rate per camera gives each one a different checksum
            pattern = f"testsrc=duration=0.2:size=320x240:rate={20 + number}"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", pattern, str(video)],
                check=True,
            )
            videos[camera] = {"0": {"relative_path": relative}}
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

    config = tmp_path / "subset.yaml"
    config.write_text(
        json.dumps({"source": source.as_posix(), "takes": TAKES}), encoding="utf-8"
    )
    return tmp_path


def build(subset):
    inventory = subset / "inventory.csv"
    result = run_inventory(
        "build", "--config", subset / "subset.yaml", "--output", inventory
    )
    return result, inventory


def check(subset, inventory):
    report = subset / "reports/report.json"  # the directory does not exist yet
    result = run_inventory("check", "--inventory", inventory, "--output", report)
    return result, json.loads(report.read_bytes()) if report.exists() else None


def read_rows(inventory):
    with inventory.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_intact_subset_is_inventoried_and_valid(subset):
    result, inventory = build(subset)

    assert result.returncode == 0, result.stderr
    rows = read_rows(inventory)
    assert [(row["take_id"], row["camera_id"]) for row in rows] == [
        ("take_a", "cam01"),
        ("take_a", "cam02"),
        ("take_a", "cam03"),
        ("take_b", "cam01"),
        ("take_b", "cam02"),
    ]
    video = subset / "source/takes/take_b/frame_aligned_videos/cam02.mp4"
    assert rows[4]["uri"] == video.as_posix()
    assert rows[4]["sha256"] == hashlib.sha256(video.read_bytes()).hexdigest()

    result, report = check(subset, inventory)

    assert result.returncode == 0, result.stderr
    assert report == {
        "valid": 5,
        "invalid": 0,
        "errors": [],
        "takes_below_two_cameras": [],
    }


def remove_video(subset):
    (subset / "source/takes/take_a/frame_aligned_videos/cam02.mp4").unlink()


def alter_video(subset):
    with (subset / "source/takes/take_a/frame_aligned_videos/cam02.mp4").open("ab") as f:
        f.write(b"x")


def select_unknown_camera(subset):
    config = subset / "subset.yaml"
    config.write_text(config.read_text("utf-8").replace("cam02", "cam09", 1), "utf-8")


def select_unknown_take(subset):
    config = subset / "subset.yaml"
    config.write_text(config.read_text("utf-8").replace("take_b", "take_z"), "utf-8")


def select_camera_twice(subset):
    config = subset / "subset.yaml"
    config.write_text(config.read_text("utf-8").replace("cam02", "cam01", 1), "utf-8")


def add_second_stream(subset):
    path = subset / "source/takes.json"
    takes = json.loads(path.read_bytes())
    takes[0]["frame_aligned_videos"]["cam02"]["1"] = {"relative_path": "other.mp4"}
    path.write_text(json.dumps(takes), encoding="utf-8")


def remove_from_source_manifest(subset):
    with gzip.open(subset / "source/.lab22/manifest.csv.gz", "wt") as file:
        file.write("# vizo-manifest format=3\npath,md5\n")


def remove_source_metadata(subset):
    (subset / "source/takes.json").unlink()


def empty_config(subset):
    (subset / "subset.yaml").write_text("")


def nest_cameras_in_config(subset):
    (subset / "subset.yaml").write_text("source: s\ntakes: {take_a: [[cam01]]}\n")


@pytest.mark.parametrize(
    ("damage", "expected"),
    [
        (remove_video, ["take_a/cam02", "cam02.mp4"]),
        (alter_video, ["take_a/cam02", "MD5"]),
        (select_unknown_camera, ["take_a/cam09"]),
        (select_unknown_take, ["take_z"]),
        (select_camera_twice, ["take_a/cam01"]),
        (add_second_stream, ["take_a/cam02", "2 streams"]),
        (remove_from_source_manifest, ["take_a/cam01", "manifest"]),
        (remove_source_metadata, ["takes.json"]),
        (empty_config, ["subset.yaml"]),
        (nest_cameras_in_config, ["subset.yaml"]),
    ],
)
def test_build_refuses_unverified_subset(subset, damage, expected):
    damage(subset)

    result, inventory = build(subset)

    assert result.returncode == 1
    assert not inventory.exists()
    [error] = result.stderr.splitlines()
    for text in expected:
        assert text in error


def write_rows(inventory, rows):
    with inventory.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def reasons(report):
    return [(e["take_id"], e["camera_id"], e["reason"]) for e in report["errors"]]


def test_dropped_path_is_reported_for_that_camera_only(subset):
    _, inventory = build(subset)
    rows = read_rows(inventory)
    rows[1]["uri"] = ""
    copy = subset / "copy.csv"
    write_rows(copy, rows)

    result, report = check(subset, copy)

    assert result.returncode == 1
    assert (report["valid"], report["invalid"]) == (4, 1)
    assert reasons(report) == [("take_a", "cam02", "missing_file")]
    assert report["takes_below_two_cameras"] == []


def test_each_bad_sample_gets_its_own_reason(subset):
    _, inventory = build(subset)
    rows = read_rows(inventory)
    alter_video(subset)  # take_a/cam02
    unreadable = Path(rows[2]["uri"])
    unreadable.write_bytes(b"not a video")
    rows[2]["sha256"] = hashlib.sha256(b"not a video").hexdigest()
    write_rows(inventory, rows)

    result, report = check(subset, inventory)

    assert result.returncode == 1
    assert (report["valid"], report["invalid"]) == (3, 2)
    assert reasons(report) == [
        ("take_a", "cam02", "checksum_mismatch"),
        ("take_a", "cam03", "unreadable"),
    ]
    assert report["takes_below_two_cameras"] == ["take_a"]


def test_take_with_one_listed_camera_fails(subset):
    _, inventory = build(subset)
    write_rows(inventory, read_rows(inventory)[:4])

    result, report = check(subset, inventory)

    assert result.returncode == 1
    assert report["invalid"] == 0
    assert report["takes_below_two_cameras"] == ["take_b"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("take_id,camera_id,uri,sha256\nt,c,a,1\nt,c,b,2\n", "t/c"),
        ("take_id,camera_id,uri,sha256\n", "no samples"),
        ("take_id,camera_id,uri\nt,c,a\n", "columns"),
        ("take_id,camera_id,uri,sha256\nt,c\n", "line 2"),
        ("", "columns"),
        (None, "inventory.csv"),
    ],
)
def test_malformed_inventory_stops_without_report(tmp_path, content, expected):
    inventory = tmp_path / "inventory.csv"
    if content is not None:
        inventory.write_text(content, encoding="utf-8")

    result, report = check(tmp_path, inventory)

    assert result.returncode == 1
    assert report is None
    [error] = result.stderr.splitlines()
    assert expected in error


def test_broken_tools_are_not_reported_as_bad_samples(tmp_path):
    inventory, report = tmp_path / "inventory.csv", tmp_path / "report.json"
    inventory.write_text("take_id,camera_id,uri,sha256\nt,c,a,1\n", encoding="utf-8")
    for tool in ("ffmpeg", "ffprobe", "ffmpeg.exe", "ffprobe.exe"):
        (tmp_path / tool).write_bytes(b"junk")
        (tmp_path / tool).chmod(0o755)

    result = run_inventory(
        "check",
        "--inventory",
        inventory,
        "--output",
        report,
        env={**os.environ, "PATH": str(tmp_path)},
    )

    assert result.returncode == 1
    assert not report.exists()
    [error] = result.stderr.splitlines()
    assert "Cannot run ffmpeg" in error
