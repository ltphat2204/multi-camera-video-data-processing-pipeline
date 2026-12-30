import json
import os
import subprocess

import pytest
from conftest import git, list_videos, run_pipeline
from test_frames import make_video
from test_release import (
    digest,
    edit,
    read_manifest,
    read_table,
    release_dir,
    run_release,
    verdicts,
)

STAGES = ["frames build", "temporal build", "visual build", "release build", "release check"]
MEASURES = ["wall_s", "frames_per_s", "video_hours_per_hour", "peak_rss_bytes", "written_bytes"]


def read_report(repo, output_dir="outputs"):
    return json.loads((repo / output_dir / "pipeline_report.json").read_bytes())


def head(repo):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


def commit_config(repo, name="run", **config):
    """Commit configs/<name>.yaml with these keys over a config without a subset."""
    config = {"inventory": "data/inventory.csv", "output_dir": "outputs"} | config
    path = f"configs/{name}.yaml"
    (repo / path).write_text(json.dumps(config))  # JSON is YAML too
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", "Add a config")
    return path


def commit_code(repo, module, function, code):
    """Commit a module that runs this code first in one of its functions."""
    path = repo / f"src/{module}.py"
    lines = path.read_text(encoding="utf-8").splitlines()
    [line] = [line for line in lines if line.startswith(f"def {function}(")]
    edit(path, line, f"{line}\n    {code}")
    git(repo, "commit", "-q", "-am", "Change the code")


def test_good_and_bad_samples_give_a_checked_release(pipeline_repo):
    manifest = read_manifest(pipeline_repo)
    assert manifest["excluded"] == [
        {"take_id": "take_a", "camera_id": "cam03", "reason": "missing_file"},
        {"take_id": "take_c", "camera_id": "cam02", "reason": "checksum_mismatch"},
    ]
    assert manifest["configs"] == {
        f"configs/{name}.yaml": digest(pipeline_repo / f"configs/{name}.yaml")
        for name in ("subset", "temporal", "visual", "pipeline")
    }
    found = verdicts(pipeline_repo)
    assert {sample: status for sample, (status, _) in found.items()} == {
        ("take_a", "cam01"): "pass",
        ("take_a", "cam02"): "pass",
        ("take_b", "cam01"): "fail",
        ("take_b", "cam02"): "fail",
        ("take_c", "cam01"): None,  # Nothing left to compare its time with
    }
    check = run_release(pipeline_repo, "check", "1.0.0")
    assert check.returncode == 0, check.stdout + check.stderr


def test_report_identifies_the_run_and_its_stages(pipeline_repo):
    report = read_report(pipeline_repo)

    assert report["dataset_version"] == "1.0.0"
    assert report["status"] == "completed"
    assert report["git_commit"] == read_manifest(pipeline_repo)["git_commit"] == head(pipeline_repo)
    assert report["config"] == "configs/pipeline.yaml"
    assert report["subset"] == "configs/subset.yaml"
    assert report["inventory"] == {
        "path": "data/inventory.csv",
        "sha256": digest(pipeline_repo / "data/inventory.csv"),
    }
    # The QA stages exit 1 because of the bad samples
    outcomes = ["completed_with_errors"] * 3 + ["completed"] * 2
    assert [(stage["stage"], stage["outcome"]) for stage in report["stages"]] == [
        *zip(STAGES, outcomes)
    ]
    assert report["stopped"] is None


def test_report_summarises_the_qa_of_the_release(pipeline_repo):
    qa = read_report(pipeline_repo)["qa"]

    assert qa["samples"] == 5
    assert qa["samples_by_status"] == {"pass": 2, "review": 0, "fail": 2, "no_verdict": 1}
    # take_b: cam01 has no PTS, cam02 is not a video, so neither has a frame to compare
    assert qa["findings_by_type"] == {"missing_camera": 2, "missing_pts": 1, "unreadable": 1}
    assert qa["excluded"] == read_manifest(pipeline_repo)["excluded"]


def test_finding_of_a_pair_is_counted_once_in_the_report(release_repo):
    uris = ["data/raw/take_a/cam01.mp4", "data/raw/take_a/cam02.mp4"]
    (release_repo / uris[1]).unlink()
    make_video(release_repo / uris[1], "-t", "0.5")
    list_videos(release_repo, *uris)

    result = run_pipeline(release_repo, "1.0.0", commit_config(release_repo))

    assert result.returncode == 0, result.stdout + result.stderr
    events = read_table(release_repo, "qa_events").to_pylist()
    assert [(row["type"], row["camera_id"]) for row in events] == [
        ("missing_coverage", "cam01"),
        ("missing_coverage", "cam02"),
    ]
    assert read_report(release_repo)["qa"]["findings_by_type"] == {"missing_coverage": 1}


def test_report_measures_every_stage_and_the_whole_run(pipeline_repo):
    report = read_report(pipeline_repo)
    performance = report["performance"]

    # Four videos were decoded, 10 frames each; the raw H.264 one declares no duration
    assert performance["frames"] == 40
    assert performance["video_s"] == 3.0
    assert performance["samples_without_duration"] == 1
    whole = performance["pipeline"]
    assert list(whole) == MEASURES
    for stage in report["stages"]:
        assert list(stage) == ["stage", "outcome", *MEASURES]
        assert all(stage[name] > 0 for name in MEASURES[:3])
        assert stage["peak_rss_bytes"] is None if os.name != "nt" else stage["peak_rss_bytes"] > 0
    assert whole["wall_s"] >= sum(stage["wall_s"] for stage in report["stages"])
    assert whole["frames_per_s"] == pytest.approx(40 / whole["wall_s"])
    assert whole["video_hours_per_hour"] == pytest.approx(3 / whole["wall_s"])
    peaks = [stage["peak_rss_bytes"] for stage in report["stages"]]
    assert whole["peak_rss_bytes"] == (max(peaks) if os.name == "nt" else None)

    outputs = pipeline_repo / "outputs"
    written = {
        "frames build": ["frames.csv", "streams.json", "frames_report.json", "contact_sheets"],
        "temporal build": ["alignment.csv", "temporal_report.json", "frame_diffs.csv"],
        "visual build": ["visual_scores.csv", "visual_report.json", "visual_contact_sheets"],
        "release build": ["releases"],
        "release check": [],
    }
    sizes = {
        stage: sum(
            file.stat().st_size
            for name in names
            for file in [outputs / name, *(outputs / name).rglob("*")]
            if file.is_file()
        )
        for stage, names in written.items()
    }
    assert {stage["stage"]: stage["written_bytes"] for stage in report["stages"]} == sizes
    assert whole["written_bytes"] == sum(sizes.values())


def test_report_describes_the_machine_and_the_limits_of_the_measures(pipeline_repo):
    report = read_report(pipeline_repo)

    machine = {"platform", "processor", "physical_cpus", "logical_cpus", "memory_bytes"}
    assert report["environment"].keys() == machine | {"versions"}
    assert report["environment"]["versions"] == read_manifest(pipeline_repo)["versions"]
    assert "not controlled" in report["measurement"]["file_cache"]
    assert "FFprobe" in report["measurement"]["peak_rss"]


def test_every_stage_runs_again_in_another_output_dir(release_repo):
    config = commit_config(release_repo)
    before = (release_repo / "outputs/frames.csv").stat().st_mtime_ns

    result = run_pipeline(release_repo, "1.0.0", config, "--output-dir", "outputs/again")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (release_repo / "outputs/again/releases/1.0.0/manifest.json").is_file()
    assert [stage["stage"] for stage in read_report(release_repo, "outputs/again")["stages"]] == STAGES
    assert not (release_repo / "outputs/releases").exists()
    assert (release_repo / "outputs/frames.csv").stat().st_mtime_ns == before
    # No subset is declared, so the release does not name one
    manifest = json.loads((release_repo / "outputs/again/releases/1.0.0/manifest.json").read_bytes())
    assert list(manifest["configs"]) == ["configs/temporal.yaml", "configs/visual.yaml", config]


STOPS = {
    "first stage": ("frames", "build", "sys.exit('No space left')", 0, "No space left"),
    "message": ("temporal", "build", "sys.exit('No space left')", 1, "No space left"),
    "exception": ("temporal", "build", "raise RuntimeError('broken')", 1, "RuntimeError: broken"),
    "killed": ("temporal", "build", "import os; os._exit(1)", 1, "terminated"),
    "new commit": (
        "visual",
        "build",
        "import subprocess; subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t',"
        " 'commit', '-q', '--allow-empty', '-m', 'x'], check=True)",
        3,
        "commit",
    ),
    "killed after the release appears": (
        "release",
        "build",
        "import os; Path.rename = lambda *paths: (os.rename(*paths), os._exit(1))",
        3,
        "terminated",
    ),
    "failed check": ("release_check", "check", "sys.exit(1)", 4, "problems"),
}  # fmt: skip


@pytest.mark.parametrize("case", STOPS)
def test_stopped_stage_stops_the_pipeline_without_a_release(release_repo, case):
    """The results of an earlier run are there, and would be enough for a release."""
    module, function, code, position, reason = STOPS[case]
    commit_code(release_repo, module, function, code)
    config = commit_config(release_repo)

    result = run_pipeline(release_repo, "1.0.0", config)

    assert result.returncode == 1
    assert not release_dir(release_repo, "1.0.0").exists()
    report = read_report(release_repo)
    assert report["status"] == "stopped"
    assert [stage["stage"] for stage in report["stages"]] == STAGES[: position + 1]
    assert report["stages"][-1]["outcome"] == "stopped"
    assert report["stopped"]["stage"] == STAGES[position]
    assert reason in report["stopped"]["reason"]
    assert STAGES[position] in result.stderr and reason in result.stderr

    *finished, stopped = report["stages"]
    whole = report["performance"]["pipeline"]
    assert all(stage[name] > 0 for stage in finished for name in MEASURES[:3])
    # A rate of a stage that did not read every frame would mean nothing
    for measures in (stopped, whole):
        assert measures["wall_s"] > 0
        assert measures["frames_per_s"] is measures["video_hours_per_hour"] is None
    assert whole["written_bytes"] == sum(stage["written_bytes"] for stage in report["stages"])
    if case == "killed":
        assert stopped["peak_rss_bytes"] is whole["peak_rss_bytes"] is None
    # The files of the earlier run say nothing about this one
    assert report["performance"]["frames"] == (30 if finished else None)
    assert report["qa"] is None
    assert report["environment"] and report["measurement"]


# These stop the pipeline itself, right after a stage that finished
FAILURES = {
    "unreadable frames": ("check", "load_frames", "sys.exit('Bad frames')", 0, "Bad frames"),
    "missing stream": ("check", "load_entries", "return {}", 0, "KeyError"),
    "QA summary": ("pipeline", "summarise_qa", "raise OSError('gone')", 4, "OSError: gone"),
    "Ctrl+C": (
        "pipeline",
        "summarise_qa",
        "import signal; signal.raise_signal(signal.SIGINT)",
        4,
        "interrupted",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", FAILURES)
def test_failure_between_stages_keeps_their_measures_but_no_release(release_repo, case):
    module, function, code, position, reason = FAILURES[case]
    commit_code(release_repo, module, function, code)

    result = run_pipeline(release_repo, "1.0.0", commit_config(release_repo))

    assert result.returncode == 1
    assert not release_dir(release_repo, "1.0.0").exists()
    report = read_report(release_repo)
    assert report["status"] == "stopped"
    assert report["stopped"]["stage"] == STAGES[position]
    assert reason in report["stopped"]["reason"] and reason in result.stderr
    assert [stage["stage"] for stage in report["stages"]] == STAGES[: position + 1]
    for stage in report["stages"]:
        assert stage["outcome"] in ("completed", "completed_with_errors")
        assert stage["wall_s"] > 0
        # Unknown only when the frames could not be counted
        assert (stage["frames_per_s"] is None) == (position == 0)
    assert report["stages"][0]["written_bytes"] > 0
    assert report["performance"]["frames"] == (30 if position else None)
    assert report["performance"]["pipeline"]["frames_per_s"] is None
    assert report["qa"] is None


@pytest.mark.parametrize(
    "module, function",
    [("release", "build"), ("release_check", "check")],
)
def test_report_that_cannot_be_written_leaves_no_release(release_repo, module, function):
    """The report cannot be written before, or after, the release is checked."""
    block = "path = output_dir / 'pipeline_report.json'; path.unlink(); path.mkdir()"
    commit_code(release_repo, module, function, block)

    result = run_pipeline(release_repo, "1.0.0", commit_config(release_repo))

    assert result.returncode == 1
    assert not release_dir(release_repo, "1.0.0").exists()
    assert "release check stopped" in result.stderr
    assert "Cannot write" in result.stderr and "Traceback" not in result.stderr


def test_release_that_another_command_made_meanwhile_is_kept(release_repo):
    code = "(output_dir / 'releases/1.0.0').mkdir(parents=True)"
    commit_code(release_repo, "visual", "build", code)

    result = run_pipeline(release_repo, "1.0.0", commit_config(release_repo))

    assert result.returncode == 1 and "already exists" in result.stderr
    assert release_dir(release_repo, "1.0.0").is_dir()
    assert read_report(release_repo)["status"] == "stopped"


def existing_version(repo):
    release_dir(repo, "1.0.0").mkdir(parents=True)
    return commit_config(repo)


def uncommitted_code(repo):
    edit(repo / "src/visual.py", "import", "\nimport")
    return "configs/run.yaml"


def uncommitted_config(repo):
    (repo / "configs/new.yaml").write_text("inventory: data/inventory.csv\noutput_dir: outputs\n")
    return "configs/new.yaml"


def ignored_config(repo):
    config = commit_config(repo)
    (repo / "data/run.yaml").write_bytes((repo / config).read_bytes())
    return "data/run.yaml"


def commit_threshold(repo, name, line):
    with open(repo / f"configs/{name}.yaml", "a", encoding="utf-8") as file:
        file.write(line)
    git(repo, "commit", "-q", "-am", "Change a threshold")
    return commit_config(repo)


def absolute_uri(repo):
    edit(repo / "data/inventory.csv", "data/raw", f"{repo.as_posix()}/data/raw")
    return commit_config(repo)


REFUSALS = {
    "existing version": (existing_version, "already exists"),
    "changed code": (uncommitted_code, "src/visual.py"),
    "new config": (uncommitted_config, "configs/new.yaml"),
    "config that Git ignores": (ignored_config, "data/run.yaml"),
    "missing config": (lambda repo: "configs/none.yaml", "configs/none.yaml"),
    "config without an inventory": (lambda repo: commit_config(repo, inventory=None), "inventory"),
    "config with an unknown key": (lambda repo: commit_config(repo, subsets="x"), "subset"),
    "missing inventory": (lambda repo: commit_config(repo, inventory="data/x.csv"), "data/x.csv"),
    "absolute URI": (absolute_uri, "relative"),
    # Of the real dataset, not of these videos
    "other subset": (lambda repo: "configs/pipeline.yaml", "take_a/cam01"),
    "bad temporal config": (
        lambda repo: commit_threshold(repo, "temporal", "freeze_threshold: -1\n"),
        "freeze_threshold",
    ),
    "bad visual config": (
        lambda repo: commit_threshold(repo, "visual", "blur_threshold: 2\n"),
        "blur_threshold",
    ),
}  # fmt: skip


def assert_refused(repo, result, message):
    assert result.returncode == 1
    assert message in result.stderr.replace("\\", "/")
    assert "Traceback" not in result.stderr
    assert "frames build" not in result.stdout
    assert not (repo / "outputs/pipeline_report.json").exists()


@pytest.mark.parametrize("case", REFUSALS)
def test_bad_input_is_refused_before_decoding(release_repo, case):
    prepare, message = REFUSALS[case]
    if case == "changed code":
        commit_config(release_repo)

    result = run_pipeline(release_repo, "1.0.0", prepare(release_repo))

    assert_refused(release_repo, result, message)


def test_malformed_version_and_missing_tools_are_refused_before_decoding(release_repo, tmp_path):
    config = commit_config(release_repo)

    assert_refused(release_repo, run_pipeline(release_repo, "1.0", config), "MAJOR.MINOR.PATCH")
    env = {**os.environ, "PATH": str(tmp_path)}
    assert_refused(release_repo, run_pipeline(release_repo, "1.0.0", config, env=env), "ffprobe")


@pytest.mark.parametrize(
    "name, inventory",
    [("24", "data/inventory_24.csv"), ("faults", "data/pipeline_faults/inventory.csv")],
)
def test_larger_and_fault_runs_use_their_own_inventory(release_repo, name, inventory):
    """The inventory of the 9 samples is there, but must not be used instead."""
    (release_repo / "data/inventory.csv").write_text("not used")

    result = run_pipeline(release_repo, "1.0.0", f"configs/pipeline_{name}.yaml")

    assert result.returncode == 1
    assert f"Cannot read inventory {inventory}" in result.stderr


def test_larger_run_accepts_only_its_24_samples(release_repo):
    (release_repo / "data/inventory.csv").rename(release_repo / "data/inventory_24.csv")

    result = run_pipeline(release_repo, "1.0.0", "configs/pipeline_24.yaml")

    assert result.returncode == 1
    missing = result.stderr.strip().rpartition("missing ")[2].split(", ")
    takes = {}
    for sample in missing:
        takes.setdefault(sample.split("/")[0], []).append(sample.split("/")[1])
    assert len(takes) == 6
    assert set(map(tuple, takes.values())) == {("cam01", "cam02", "cam03", "cam04")}
