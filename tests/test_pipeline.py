import json
import os
import subprocess

import pytest
from conftest import git, run_pipeline
from test_release import digest, edit, read_manifest, release_dir, run_release, verdicts

STAGES = ["frames build", "temporal build", "visual build", "release build", "release check"]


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


def commit_code(repo, stage, line, code):
    """Commit a stage with this code in front of the first line of its build or check."""
    edit(repo / f"src/{stage}.py", line, f"{code}\n{line}")
    git(repo, "commit", "-q", "-am", "Change a stage")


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
    assert report["stages"] == [
        {"stage": stage, "outcome": outcome} for stage, outcome in zip(STAGES, outcomes)
    ]
    assert report["stopped"] is None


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


BUILD = "    rows, reports, differences = [], [], []"  # In temporal build
STOPS = {
    "message": ("temporal", BUILD, "    sys.exit('No space left')", 1, "No space left"),
    "exception": ("temporal", BUILD, "    raise RuntimeError('broken')", 1, "RuntimeError: broken"),
    "killed": ("temporal", BUILD, "    import os; os._exit(1)", 1, "terminated"),
    "new commit": (
        "visual",
        "    thresholds = load_thresholds(config)\n    rows",
        "    import subprocess; subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t',"
        " 'commit', '-q', '--allow-empty', '-m', 'x'], check=True)",
        3,
        "commit",
    ),
    "failed check": ("release_check", "    count = 0", "    sys.exit(1)", 4, "problems"),
}  # fmt: skip


@pytest.mark.parametrize("case", STOPS)
def test_stopped_stage_stops_the_pipeline_without_a_release(release_repo, case):
    """The results of an earlier run are there, and would be enough for a release."""
    stage, line, code, position, reason = STOPS[case]
    commit_code(release_repo, stage, line, code)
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
