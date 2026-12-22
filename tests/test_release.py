import csv
import hashlib
import json
import os
import re
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from conftest import git

STREAM = [
    "stream_id", "container", "codec", "profile", "pixel_format", "width", "height",
    "avg_frame_rate", "r_frame_rate", "time_base", "start_pts", "duration_s",
    "declared_frames", "has_b_frames",
]  # fmt: skip
SCORES = ["brightness", "black_ratio", "clipped_ratio", "sharpness", "occlusion"]


def run_release(repo, *arguments):
    return subprocess.run(
        [sys.executable, "-m", "src.release", *arguments],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def release_dir(repo, version):
    return repo / "outputs/releases" / version


def read_table(repo, name, version="1.0.0"):
    return pq.read_table(release_dir(repo, version) / f"{name}.parquet")


def read_manifest(repo, version="1.0.0"):
    return json.loads((release_dir(repo, version) / "manifest.json").read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def edit(path, old, new, count=1):
    """Replace text without making the file look newer than the results made from it."""
    text = path.read_text(encoding="utf-8")
    assert old in text
    stat = path.stat()
    path.write_text(text.replace(old, new, count), encoding="utf-8", newline="")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def edit_json(path, change):
    content = json.loads(path.read_bytes())
    change(content)
    edit(path, path.read_text(encoding="utf-8"), json.dumps(content))


def drop_last_line(path):
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    edit(path, "".join(lines), "".join(lines[:-1]))


def test_release_has_every_sample_and_frame_of_the_real_stages(release_repo):
    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in release_dir(release_repo, "1.0.0").iterdir()) == [
        "data_dictionary.md", "frames.parquet", "manifest.json", "recordings.parquet",
    ]  # fmt: skip
    assert [path.name for path in (release_repo / "outputs/releases").iterdir()] == ["1.0.0"]
    with open(release_repo / "data/inventory.csv", encoding="utf-8", newline="") as file:
        inventory = list(csv.DictReader(file))
    recordings = read_table(release_repo, "recordings").to_pylist()
    assert [{key: row[key] for key in inventory[0]} for row in recordings] == inventory
    streams = json.loads((release_repo / "outputs/streams.json").read_bytes())
    assert [{key: row[key] for key in streams[0]} for row in recordings[:3]] == streams
    # Its checksum is right, but it is not a video
    assert {recordings[3][column] for column in STREAM} == {None}

    frames = read_table(release_repo, "frames")
    assert frames.schema.field("frame_index").type == pa.int64()
    assert frames.schema.field("mean_abs_diff").type == pa.float64()
    frames = frames.to_pylist()
    with open(release_repo / "outputs/frames.csv", encoding="utf-8", newline="") as file:
        manifest = list(csv.DictReader(file))
    keys = ["take_id", "camera_id", "frame_index", "pts", "time_base", "timestamp_s"]
    assert [
        ["" if row[key] is None else str(row[key]) for key in keys] for row in frames
    ] == [[row[key] for key in keys] for row in manifest]
    # An empty cell is null, neither 0 nor an empty string
    no_pts = [row for row in frames if row["take_id"] == "take_b"]
    assert len(no_pts) == 10
    assert {(row["pts"], row["timestamp_s"]) for row in no_pts} == {(None, None)}
    assert [row["frame_index"] for row in frames if row["mean_abs_diff"] is None] == [0] * 3
    assert all(isinstance(row[score], float) for row in frames for score in SCORES)
    assert frames[1]["mean_abs_diff"] > 0


def test_manifest_describes_the_release_and_its_origin(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    manifest = read_manifest(release_repo)
    assert list(manifest) == [
        "dataset_version", "schema_version", "created_at", "git_commit", "source",
        "timestamp_convention", "configs", "inputs", "versions", "files",
    ]  # fmt: skip
    assert manifest["dataset_version"] == "1.0.0"
    assert manifest["source"] == {"name": "Ego-Exo4D", "version": "v2"}
    head = ["git", "rev-parse", "HEAD"]
    head = subprocess.check_output(head, cwd=release_repo, text=True).strip()
    assert manifest["git_commit"] == head
    assert manifest["configs"] == {
        name: digest(release_repo / name)
        for name in ("configs/temporal.yaml", "configs/visual.yaml")
    }
    outputs = [
        "frames.csv", "streams.json", "frames_report.json", "alignment.csv",
        "temporal_report.json", "frame_diffs.csv", "visual_scores.csv", "visual_report.json",
    ]  # fmt: skip
    assert manifest["inputs"] == {
        "inventory.csv": digest(release_repo / "data/inventory.csv")
    } | {name: digest(release_repo / "outputs" / name) for name in outputs}
    assert {"python", "pyarrow", "av", "ffmpeg", "ffprobe"} <= manifest["versions"].keys()
    release = release_dir(release_repo, "1.0.0")
    rows = {"recordings.parquet": {"rows": 4}, "frames.parquet": {"rows": 30}}
    assert manifest["files"] == {
        name: rows.get(name, {})
        | {"bytes": (release / name).stat().st_size, "sha256": digest(release / name)}
        for name in ("recordings.parquet", "frames.parquet", "data_dictionary.md")
    }


def test_data_dictionary_describes_every_column(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    path = release_dir(release_repo, "1.0.0") / "data_dictionary.md"
    sections = path.read_text(encoding="utf-8").split("\n## ")[1:]
    assert [section.split("\n")[0] for section in sections] == ["`recordings`", "`frames`"]
    for name, section in zip(("recordings", "frames"), sections):
        lines = re.findall(r"^\| `.*\|$", section, re.MULTILINE)
        cells = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
        schema = read_table(release_repo, name).schema
        assert [row[:2] for row in cells] == [[f"`{f.name}`", str(f.type)] for f in schema]
        # Type, unit, description and the meaning of an empty value
        assert all(len(row) == 5 and all(row) for row in cells)


def test_same_inputs_give_the_same_bytes(release_repo):
    for version in ("1.0.0", "1.0.1"):
        assert run_release(release_repo, "build", version).returncode == 0

    first, second = (release_dir(release_repo, v) for v in ("1.0.0", "1.0.1"))
    for name in ("recordings.parquet", "frames.parquet", "data_dictionary.md"):
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_existing_version_is_refused_and_kept(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    release = release_dir(release_repo, "1.0.0")
    before = {path.name: path.read_bytes() for path in release.iterdir()}

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 1
    assert "already exists" in result.stderr
    assert {path.name: path.read_bytes() for path in release.iterdir()} == before


@pytest.mark.parametrize("version", ["1.0", "v1.0.0", "01.0.0", "1.0.0-rc1", "../1.0.0", ""])
def test_malformed_version_is_refused(built_repo, version):
    result = run_release(built_repo, "build", version)

    assert result.returncode == 1
    assert "MAJOR.MINOR.PATCH" in result.stderr
    assert not (built_repo / "outputs/releases").exists()


def test_sample_that_a_later_stage_read_in_part_keeps_all_its_frames(release_repo):
    outputs = release_repo / "outputs"

    def fail(report):
        report["takes"][1]["cameras"][0]["decode_error"] = "Decoded 9 of 10 frames"

    drop_last_line(outputs / "visual_scores.csv")
    drop_last_line(outputs / "frame_diffs.csv")
    edit_json(outputs / "temporal_report.json", fail)
    edit_json(outputs / "visual_report.json", fail)

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr
    *_, before, last = read_table(release_repo, "frames").to_pylist()
    assert before["brightness"] is not None
    assert last["frame_index"] == 9
    assert {last[column] for column in [*SCORES, "mean_abs_diff"]} == {None}


def test_config_rewritten_with_the_same_values_is_accepted(release_repo):
    # As after a checkout: only the modification time moves
    for name in ("temporal", "visual"):
        os.utime(release_repo / f"configs/{name}.yaml")

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr


def set_threshold(repo, name, line):
    with open(repo / f"configs/{name}.yaml", "a", encoding="utf-8") as file:
        file.write(line)
    git(repo, "commit", "-q", "-am", "Change a threshold")


def touch(repo, name, seconds):
    path = repo / name
    time = path.stat().st_mtime + seconds
    os.utime(path, (time, time))


def add_timesync(repo):
    """Download the source metadata after the results were made."""
    take = {"take_name": "take_a", "capture": {"root_dir": "captures/a"}}
    (repo / "data/raw/takes.json").write_text(json.dumps([take]))
    os.utime(repo / "data/raw/takes.json", (0, 0))
    (repo / "data/raw/captures/a").mkdir(parents=True)
    (repo / "data/raw/captures/a/timesync.csv").write_text("cam01_global_time\n1\n")


def report_reason(reason):
    return lambda repo: edit(repo / "outputs/frames_report.json", "unreadable", reason)


BAD_INPUTS = {
    "changed code": (
        lambda repo: edit(repo / "src/release.py", "import", "\nimport"),
        "src/release.py",
    ),
    "new code": (lambda repo: (repo / "src/new.py").write_text(""), "src/new.py"),
    "changed config": (
        lambda repo: edit(repo / "configs/subset.yaml", "source", "# x\nsource"),
        "configs/subset.yaml",
    ),
    "new config": (lambda repo: (repo / "configs/new.yaml").write_text(""), "configs/new.yaml"),
    "missing video": (
        lambda repo: (repo / "data/raw/take_a/cam01.mp4").unlink(),
        "take_a/cam01",
    ),
    "changed video": (
        lambda repo: edit(repo / "data/raw/take_b/cam02.mp4", "not", "now"),
        "SHA-256",
    ),
    "absolute URI": (
        lambda repo: edit(repo / "data/inventory.csv", "data/raw", f"{repo.as_posix()}/data/raw"),
        "relative",
    ),
    "rooted URI": (lambda repo: edit(repo / "data/inventory.csv", "data/raw", "/data/raw"), "relative"),
    "URI outside the root": (
        lambda repo: edit(repo / "data/inventory.csv", "data/raw", "../repo/data/raw"),
        "relative",
    ),
    "other freeze threshold": (
        lambda repo: edit(repo / "outputs/temporal_report.json", '"freeze_threshold": ', '"freeze_threshold": 1'),
        "temporal_report.json",
    ),
    "other visual threshold": (
        lambda repo: set_threshold(repo, "visual", "blur_threshold: 0.1\n"),
        "visual_report.json",
    ),
    "report without thresholds": (
        lambda repo: edit_json(repo / "outputs/temporal_report.json", lambda r: r.pop("thresholds")),
        "temporal_report.json",
    ),
    "broken CSV": (
        lambda repo: edit(repo / "outputs/visual_scores.csv", "brightness", "light"),
        "visual_scores.csv",
    ),
    "empty score": (
        lambda repo: empty_score(repo),
        "visual_scores.csv",
    ),
    "broken JSON": (
        lambda repo: edit(repo / "outputs/streams.json", "[", "{"),
        "streams.json",
    ),
    "wrong stream type": (
        lambda repo: edit(repo / "outputs/streams.json", '"width": 320', '"width": "wide"'),
        "recordings table",
    ),
    "missing stream key": (
        lambda repo: edit_json(repo / "outputs/streams.json", lambda s: s[0].pop("codec")),
        "streams.json",
    ),
    "missing stream": (
        lambda repo: edit_json(repo / "outputs/streams.json", lambda s: s.pop()),
        "take_b/cam01",
    ),
    "sample outside the inventory": (
        lambda repo: edit_json(repo / "outputs/streams.json", lambda s: s.append(s[0] | {"camera_id": "x"})),
        "take_a/x",
    ),
    "missing frame": (
        lambda repo: drop_last_line(repo / "outputs/frames.csv"),
        "take_b/cam01",
    ),
    "missing score": (
        lambda repo: drop_clean_score(repo),
        "visual_scores.csv",
    ),
    "missing difference": (
        lambda repo: drop_last_line(repo / "outputs/frame_diffs.csv"),
        "frame_diffs.csv",
    ),
    "other score time": (
        lambda repo: edit(repo / "outputs/visual_scores.csv", "cam01,1,0.1,", "cam01,1,0.2,"),
        "visual_scores.csv",
    ),
    "camera missing in a report": (
        lambda repo: edit_json(repo / "outputs/visual_report.json", lambda r: r["takes"][1]["cameras"].pop()),
        "visual_report.json",
    ),
    # The video matches its checksum now, so this result is from before
    "report of a missing file": (report_reason("missing_file"), "frames_report.json"),
    "report of another checksum": (report_reason("checksum_mismatch"), "frames_report.json"),
    "newer inventory": (lambda repo: touch(repo, "data/inventory.csv", 3600), "older"),
    "newer video": (lambda repo: touch(repo, "data/raw/take_a/cam02.mp4", 3600), "older"),
    "newer frames.csv": (lambda repo: touch(repo, "outputs/frames.csv", 3600), "older"),
    "newer frames_report.json": (
        lambda repo: touch(repo, "outputs/frames_report.json", 3600),
        "visual_scores.csv is older",
    ),
    "newer timesync": (add_timesync, "alignment.csv is older"),
} | {
    f"missing {name}": (lambda repo, name=name: (repo / "outputs" / name).unlink(), name)
    for name in (
        "frames.csv", "streams.json", "frames_report.json", "alignment.csv",
        "temporal_report.json", "frame_diffs.csv", "visual_scores.csv", "visual_report.json",
    )
}  # fmt: skip


def drop_clean_score(repo):
    # Not in take_b, whose error in the frame report would explain a missing score
    path = repo / "outputs/visual_scores.csv"
    [line] = re.findall(r"^take_a,cam02,9,.*\n", path.read_text(encoding="utf-8"), re.M)
    edit(path, line, "")


def empty_score(repo):
    path = repo / "outputs/visual_scores.csv"
    row = path.read_text(encoding="utf-8").splitlines()[1]
    cells = row.split(",")
    edit(path, row, ",".join([*cells[:4], "", *cells[5:]]))


@pytest.mark.parametrize("case", BAD_INPUTS)
def test_bad_input_is_refused_without_a_release(release_repo, case):
    change, message = BAD_INPUTS[case]
    change(release_repo)

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 1
    assert message in result.stderr.replace("\\", "/")
    assert "Traceback" not in result.stderr
    assert not (release_repo / "outputs/releases").exists()
