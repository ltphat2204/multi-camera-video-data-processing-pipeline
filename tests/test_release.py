import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from conftest import git, run_stages
from test_frames import ROOT, make_video

STREAM = [
    "stream_id", "container", "codec", "profile", "pixel_format", "width", "height",
    "avg_frame_rate", "r_frame_rate", "time_base", "start_pts", "duration_s",
    "declared_frames", "has_b_frames",
]  # fmt: skip
SCORES = ["brightness", "black_ratio", "clipped_ratio", "sharpness", "occlusion"]

TABLES = ["recordings", "frames", "qa_events", "alignment"]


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
        "alignment.parquet", "data_dictionary.md", "frames.parquet", "manifest.json",
        "qa_events.parquet", "recordings.parquet",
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
        "timestamp_convention", "configs", "inputs", "versions", "excluded", "files",
    ]  # fmt: skip
    assert manifest["dataset_version"] == "1.0.0"
    # Samples that cannot be read stay in the release
    assert manifest["excluded"] == []
    assert manifest["source"] == {"name": "Ego-Exo4D", "version": "v2"}
    head = ["git", "rev-parse", "HEAD"]
    head = subprocess.check_output(head, cwd=release_repo, text=True).strip()
    assert manifest["git_commit"] == head
    assert manifest["configs"] == {
        name: digest(release_repo / name)
        for name in ("configs/subset.yaml", "configs/temporal.yaml", "configs/visual.yaml")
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
    # Both cameras of take_b failed to decode, and neither has a time; take_a has no finding
    rows = {"recordings": 4, "frames": 30, "qa_events": 4, "alignment": 20}
    assert manifest["files"] == {
        name: count
        | {"bytes": (release / name).stat().st_size, "sha256": digest(release / name)}
        for name, count in [
            *((f"{table}.parquet", {"rows": rows[table]}) for table in TABLES),
            ("data_dictionary.md", {}),
        ]
    }


def test_manifest_records_the_subset_config_that_was_given(release_repo):
    (release_repo / "configs/other.yaml").write_text("source: data/raw\n")
    git(release_repo, "add", ".")
    git(release_repo, "commit", "-q", "-m", "Add a subset")

    result = run_release(release_repo, "build", "1.0.0", "--subset-config", "configs/other.yaml")

    assert result.returncode == 0, result.stderr
    configs = read_manifest(release_repo)["configs"]
    assert configs["configs/other.yaml"] == digest(release_repo / "configs/other.yaml")
    assert "configs/subset.yaml" not in configs


def test_data_dictionary_describes_every_column(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    path = release_dir(release_repo, "1.0.0") / "data_dictionary.md"
    sections = path.read_text(encoding="utf-8").split("\n## ")[1:]
    assert [section.split("\n")[0] for section in sections] == [f"`{name}`" for name in TABLES]
    for name, section in zip(TABLES, sections):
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
    for name in (*(f"{table}.parquet" for table in TABLES), "data_dictionary.md"):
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


def verdicts(repo):
    return {
        (row["take_id"], row["camera_id"]): (row["qa_status"], row["qa_detail"])
        for row in read_table(repo, "recordings").to_pylist()
    }


def add_finding(repo, stage, **cells):
    """Add a finding to take_a, and the verdict the visual stage gives with it."""
    finding = {"camera_id": "cam01", "type": "blur", "severity": "suspicion"}
    finding |= {"start_s": 0.2, "end_s": 0.5, "value": 0.05} | cells

    def change(report):
        report["takes"][0]["findings"].append(finding)
        if stage == "visual":
            verdict = "fail" if finding["severity"] == "error" else "review"
            report["takes"][0]["cameras"][0]["verdict"] = verdict

    edit_json(repo / f"outputs/{stage}_report.json", change)


def mark(repo, stage, take=0, **cells):
    edit_json(
        repo / f"outputs/{stage}_report.json",
        lambda report: report["takes"][take]["cameras"][0].update(cells),
    )


def test_verdicts_of_the_real_stages(release_repo):
    make_video(release_repo / "data/raw/take_b/cam01.mp4")
    make_video(release_repo / "data/raw/take_b/cam03.mp4", "-t", "0.5")
    (release_repo / "data/raw/take_c").mkdir()
    make_video(release_repo / "data/raw/take_c/cam01.mp4")
    run_stages(
        release_repo,
        "data/raw/take_a/cam01.mp4",
        "data/raw/take_a/cam02.mp4",
        "data/raw/take_b/cam01.mp4",
        "data/raw/take_b/cam02.mp4",
        "data/raw/take_b/cam03.mp4",
        "data/raw/take_c/cam01.mp4",
    )

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr
    found = verdicts(release_repo)
    assert {sample: status for sample, (status, _) in found.items()} == {
        ("take_a", "cam01"): "pass",
        ("take_a", "cam02"): "pass",
        ("take_b", "cam01"): "fail",  # Through the pair: cam03 ends early
        ("take_b", "cam02"): "fail",
        ("take_b", "cam03"): "fail",
        ("take_c", "cam01"): None,
    }
    assert found["take_a", "cam01"][1] is None
    assert "hai camera" in found["take_c", "cam01"][1]
    assert "unreadable" in found["take_b", "cam02"][1]
    events = read_table(release_repo, "qa_events").to_pylist()
    decode, missing, *pair = events
    assert decode == {
        "event_id": 1, "take_id": "take_b", "camera_id": "cam02", "stage": "decode",
        "type": "unreadable", "severity": "error",
        "start_s": None, "end_s": None, "value": None, "at": None,
    }  # fmt: skip
    assert (missing["event_id"], missing["type"]) == (2, "missing_camera")
    assert [(row["event_id"], row["camera_id"]) for row in pair] == [(3, "cam01"), (3, "cam03")]
    assert {(row["stage"], row["type"], row["at"]) for row in pair} == {
        ("temporal", "missing_coverage", "end")
    }
    assert {(row["start_s"], row["end_s"]) for row in pair} == {(0.5, 1.0)}


@pytest.fixture(scope="module")
def damaged_repo(built_repo, tmp_path_factory):
    """The outputs of the real stages when videos were lost or changed before them.

    take_a lost the first of its three cameras; take_b and take_c keep one camera, which is
    not a video in take_c; the only video of take_d has another checksum.
    """
    repo = shutil.copytree(built_repo, tmp_path_factory.mktemp("damaged") / "repo")
    raw = repo / "data/raw"
    for take in ("take_c", "take_d"):
        (raw / take).mkdir()
    for name in ("take_a/cam03", "take_b/cam01", "take_c/cam02", "take_d/cam01"):
        make_video(raw / f"{name}.mp4")
    (raw / "take_c/cam01.mp4").write_text("not a video")

    def damage():
        (raw / "take_a/cam01.mp4").rename(repo / "lost.mp4")
        (raw / "take_c/cam02.mp4").unlink()
        for name in ("take_b/cam02", "take_d/cam01"):
            with open(raw / f"{name}.mp4", "ab") as file:
                file.write(b"changed")

    names = ["take_a/cam01", "take_a/cam02", "take_a/cam03", "take_b/cam01", "take_b/cam02"]
    names += ["take_c/cam01", "take_c/cam02", "take_d/cam01"]
    run_stages(repo, *(f"data/raw/{name}.mp4" for name in names), damage=damage)
    return repo


def test_lost_and_changed_videos_are_excluded_from_the_release(damaged_repo, tmp_path):
    repo = shutil.copytree(damaged_repo, tmp_path / "repo")

    result = run_release(repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr
    assert read_manifest(repo)["excluded"] == [
        {"take_id": "take_a", "camera_id": "cam01", "reason": "missing_file"},
        {"take_id": "take_b", "camera_id": "cam02", "reason": "checksum_mismatch"},
        {"take_id": "take_c", "camera_id": "cam02", "reason": "missing_file"},
        {"take_id": "take_d", "camera_id": "cam01", "reason": "checksum_mismatch"},
    ]
    found = verdicts(repo)
    assert {sample: status for sample, (status, _) in found.items()} == {
        ("take_a", "cam02"): "pass",
        ("take_a", "cam03"): "pass",
        ("take_b", "cam01"): None,  # Nothing left to compare its time with
        ("take_c", "cam01"): "fail",
    }
    assert found["take_a", "cam02"][1] is None
    assert "hai camera" in found["take_b", "cam01"][1]
    tables = {name: read_table(repo, name).to_pylist() for name in TABLES}
    samples = {
        name: {(row["take_id"], row["camera_id"]) for row in rows}
        for name, rows in tables.items()
    }
    assert samples["frames"] == {("take_a", "cam02"), ("take_a", "cam03"), ("take_b", "cam01")}
    assert samples["alignment"] == {("take_a", "cam03")}
    assert len(tables["alignment"]) == 10
    # Numbered without a hole where the findings of excluded samples were
    assert [(row["event_id"], row["take_id"], row["type"]) for row in tables["qa_events"]] == [
        (1, "take_c", "unreadable"), (2, "take_c", "missing_camera"),
    ]  # fmt: skip
    check = run_release(repo, "check", "1.0.0")
    assert check.returncode == 0, check.stdout + check.stderr


@pytest.mark.parametrize("content", ["restored", "changed"])
def test_lost_video_that_is_back_after_the_stages_is_refused(damaged_repo, tmp_path, content):
    repo = shutil.copytree(damaged_repo, tmp_path / "repo")
    # The original keeps its old modification time, so only its state tells
    video = (repo / "lost.mp4").rename(repo / "data/raw/take_a/cam01.mp4")
    if content == "changed":
        stat = video.stat()
        video.write_bytes(video.read_bytes() + b"changed")
        os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    result = run_release(repo, "build", "1.0.0")

    assert result.returncode == 1
    assert "frames_report.json" in result.stderr and "take_a/cam01" in result.stderr
    assert "out of date" in result.stderr
    assert not (repo / "outputs/releases").exists()


def test_release_without_any_sample_is_refused(release_repo):
    videos = ["data/raw/take_a/cam01.mp4", "data/raw/take_a/cam02.mp4"]

    def damage():
        for video in videos:
            (release_repo / video).unlink()

    run_stages(release_repo, *videos, damage=damage)

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 1
    assert "every sample is excluded" in result.stderr
    assert not (release_repo / "outputs/releases").exists()


def test_suspicion_gives_review_to_its_camera_only(release_repo):
    add_finding(release_repo, "visual")

    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    found = verdicts(release_repo)
    assert found["take_a", "cam01"] == ("review", None)
    assert found["take_a", "cam02"] == ("pass", None)
    event = read_table(release_repo, "qa_events").to_pylist()[0]
    assert event == {
        "event_id": 1, "take_id": "take_a", "camera_id": "cam01", "stage": "visual",
        "type": "blur", "severity": "suspicion",
        "start_s": 0.2, "end_s": 0.5, "value": 0.05, "at": None,
    }  # fmt: skip


@pytest.mark.parametrize("severity, status", [("error", "fail"), ("suspicion", "review")])
def test_finding_of_a_pair_counts_for_both_cameras(release_repo, severity, status):
    pair = {"camera_id": None, "cameras": ["cam01", "cam02"], "severity": severity}
    add_finding(release_repo, "temporal", **pair)

    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    found = verdicts(release_repo)
    assert found["take_a", "cam01"] == found["take_a", "cam02"] == (status, None)
    events = read_table(release_repo, "qa_events").to_pylist()[:2]
    assert [(row["event_id"], row["camera_id"]) for row in events] == [(1, "cam01"), (1, "cam02")]


@pytest.mark.parametrize(
    "stage, cells, status, reason",
    [
        ("temporal", {"decode_error": "Decoded 9 of 10"}, None, "Decoded 9 of 10"),
        ("visual", {"decode_error": "Decoded 9 of 10", "verdict": None}, None, "Decoded 9 of 10"),
        ("visual", {"texture_error": "No texture", "verdict": None}, None, "texture"),
        ("visual", {"sheet_error": "Cannot decode again"}, "pass", None),
    ],
)
def test_incomplete_step_leaves_no_verdict(release_repo, stage, cells, status, reason):
    mark(release_repo, stage, **cells)

    assert run_release(release_repo, "build", "1.0.0").returncode == 0

    found, detail = verdicts(release_repo)["take_a", "cam01"]
    assert found == status
    assert detail is None if reason is None else reason in detail
    assert verdicts(release_repo)["take_a", "cam02"] == ("pass", None)


def test_suspicion_does_not_hide_an_incomplete_step_but_an_error_does(release_repo):
    mark(release_repo, "temporal", decode_error="Decoded 9 of 10")
    add_finding(release_repo, "visual")
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    status, detail = verdicts(release_repo)["take_a", "cam01"]
    assert status is None and "Decoded 9 of 10" in detail

    add_finding(release_repo, "visual", severity="error")
    assert run_release(release_repo, "build", "1.0.1").returncode == 0
    recordings = read_table(release_repo, "recordings", "1.0.1").to_pylist()
    assert recordings[0]["qa_status"] == "fail"
    assert "Decoded 9 of 10" in recordings[0]["qa_detail"]


def test_alignment_keeps_every_row_of_the_temporal_stage(release_repo):
    make_video(release_repo / "data/raw/take_a/cam02.mp4", "-y", "-vf", "setpts=PTS+0.2/TB")
    run_stages(
        release_repo,
        "data/raw/take_a/cam01.mp4",
        "data/raw/take_a/cam02.mp4",
        "data/raw/take_b/cam01.h264",
        "data/raw/take_b/cam02.mp4",
    )

    result = run_release(release_repo, "build", "1.0.0")

    assert result.returncode == 0, result.stderr
    path = release_repo / "outputs/alignment.csv"
    with open(path, encoding="utf-8", newline="") as file:
        expected = list(csv.DictReader(file))
    rows = read_table(release_repo, "alignment").to_pylist()
    assert [
        {name: "" if value is None else str(value) for name, value in row.items()} for row in rows
    ] == expected
    # Frames of either side without a counterpart, and a take without a reference camera
    unmatched = [row for row in rows if row["status"] == "unmatched"]
    assert any(row["take_id"] == "take_a" and row["frame_index"] is None for row in unmatched)
    assert any(row["take_id"] == "take_a" and row["frame_index"] is not None for row in unmatched)
    assert any(row["reference_camera_id"] is None for row in unmatched)


def test_documented_queries_work_with_pyarrow_alone(release_repo, monkeypatch):
    mark(release_repo, "temporal", decode_error="Decoded 9 of 10")
    pair = {"camera_id": None, "cameras": ["cam01", "cam02"]}
    add_finding(release_repo, "temporal", type="offset", **pair)
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    text = (ROOT / "docs/technicals/release.md").read_text(encoding="utf-8")
    [code] = re.findall(r"```python\n(.*?)```", text, re.DOTALL)
    assert "src" not in code
    monkeypatch.chdir(release_repo)

    found = {}
    exec(code, found)

    samples = {
        name: [(row["take_id"], row["camera_id"]) for row in found[name].to_pylist()]
        for name in ("take", "usable", "unjudged")
    }
    assert samples == {
        "take": [("take_a", "cam01"), ("take_a", "cam02")],
        "usable": [("take_a", "cam02")],
        "unjudged": [("take_a", "cam01")],
    }
    assert found["frames"].column_names == ["frame_index", "timestamp_s", "sharpness"]
    assert len(found["frames"]) == 10
    assert found["events"].column("type").to_pylist() == ["offset"]
    assert found["event_count"] == 5  # The pair once, and four of take_b
    assert found["usable_frames"].num_rows == 10
    assert len(found["pairs"]) == 10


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
    "alignment without a column": (
        lambda repo: edit(repo / "outputs/alignment.csv", "delta_s", "delta"),
        "alignment.csv",
    ),
    "alignment row missing": (
        lambda repo: drop_last_line(repo / "outputs/alignment.csv"),
        "alignment.csv",
    ),
    "alignment row twice": (
        lambda repo: edit_alignment(repo, lambda line: f"{line}\n{line}"),
        "alignment.csv",
    ),
    "alignment of another take": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("take_a", "take_x")),
        "take_x/cam02",
    ),
    "alignment of another camera": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("cam02", "cam09")),
        "take_a/cam09",
    ),
    "alignment with another reference": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("cam01", "cam09")),
        "alignment.csv",
    ),
    "alignment of another frame": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("cam02,0,", "cam02,99,")),
        "alignment.csv",
    ),
    "alignment of another reference frame": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("cam01,0,", "cam01,99,")),
        "alignment.csv",
    ),
    "alignment with another status": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("matched", "unmatched")),
        "alignment.csv",
    ),
    "alignment with text for a number": (
        lambda repo: edit_alignment(repo, lambda line: line.replace("cam02,0,0.0,", "cam02,0,x,")),
        "alignment.csv",
    ),
    "finding of another camera": (
        lambda repo: add_finding(repo, "temporal", camera_id="cam09"),
        "cam09",
    ),
    "finding of a pair with another camera": (
        lambda repo: add_finding(repo, "temporal", camera_id=None, cameras=["cam01", "cam09"]),
        "cam09",
    ),
    "finding of one camera as a pair": (
        lambda repo: add_finding(repo, "temporal", camera_id=None, cameras=["cam01", "cam01"]),
        "temporal_report.json",
    ),
    "finding without a camera": (
        lambda repo: add_finding(repo, "temporal", camera_id=None),
        "temporal_report.json",
    ),
    "finding of another severity": (
        lambda repo: add_finding(repo, "temporal", severity="warning"),
        "temporal_report.json",
    ),
    "finding with text for a time": (
        lambda repo: add_finding(repo, "visual", start_s="0.2"),
        "visual_report.json",
    ),
    "finding that ends before it starts": (
        lambda repo: add_finding(repo, "temporal", start_s=0.6),
        "temporal_report.json",
    ),
    "finding with an infinite value": (
        lambda repo: add_finding(repo, "temporal", value=float("inf")),
        "temporal_report.json",
    ),
    "report without findings": (
        lambda repo: edit_json(repo / "outputs/visual_report.json", lambda r: r["takes"][0].pop("findings")),
        "visual_report.json",
    ),
    "report of another take": (
        lambda repo: edit_json(
            repo / "outputs/temporal_report.json",
            lambda r: r["takes"].append({"take_id": "take_x", "cameras": [], "findings": []}),
        ),
        "take_x",
    ),
    "report without the timing limit": (
        lambda repo: edit_json(repo / "outputs/temporal_report.json", lambda r: r["takes"][1].pop("timing_limit")),
        "temporal_report.json",
    ),
    "empty decode error": (
        lambda repo: mark(repo, "temporal", decode_error=None),
        "temporal_report.json",
    ),
    # Without its finding, the camera would pass
    "verdict without its reason": (
        lambda repo: mark(repo, "visual", verdict=None),
        "visual_report.json",
    ),
    "decode error without a reason": (
        lambda repo: edit_json(repo / "outputs/frames_report.json", lambda r: r["errors"][0].pop("reason")),
        "frames_report.json",
    ),
} | {
    f"missing {name}": (lambda repo, name=name: (repo / "outputs" / name).unlink(), name)
    for name in (
        "frames.csv", "streams.json", "frames_report.json", "alignment.csv",
        "temporal_report.json", "frame_diffs.csv", "visual_scores.csv", "visual_report.json",
    )
}  # fmt: skip


def edit_alignment(repo, change):
    """Change the first row, the pair of the first frames of take_a."""
    path = repo / "outputs/alignment.csv"
    line = path.read_text(encoding="utf-8").splitlines()[1]
    assert change(line) != line
    edit(path, line, change(line))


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
