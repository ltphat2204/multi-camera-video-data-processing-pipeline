import hashlib
import json
import shutil
import subprocess
import sys

import pytest
from test_frames import ROOT, make_video


def git(repo, *command):
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
        + ["-c", "commit.gpgsign=false", *command],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def copy_code(repo):
    """Commit a copy of the code and its configs in a new Git repo."""
    ignore = shutil.ignore_patterns("__pycache__")
    for name in ("src", "configs"):
        shutil.copytree(ROOT / name, repo / name, ignore=ignore)
    for name in (".gitignore", ".gitattributes"):
        shutil.copy(ROOT / name, repo)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "Copy the code")


def list_videos(repo, *uris):
    """Write the inventory of these videos, data/raw/<take>/<camera>.*."""
    lines = ["take_id,camera_id,uri,sha256"]
    for uri in uris:
        sha256 = hashlib.sha256((repo / uri).read_bytes()).hexdigest()
        lines.append(f"{uri.split('/')[2]},{uri.split('/')[3][:5]},{uri},{sha256}")
    (repo / "data/inventory.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_stages(repo, *uris, damage=None):
    """List these videos and run every stage on them.

    damage() runs in between, to change videos after their checksum is listed.
    """
    list_videos(repo, *uris)
    if damage:
        damage()
    for stage in ("frames", "temporal", "visual"):
        command = [sys.executable, "-m", f"src.{stage}", "build"]
        result = subprocess.run(command, cwd=repo, capture_output=True, text=True)
        # 1 for a bad sample, but never a message that the stage stopped
        assert result.returncode in (0, 1) and result.stderr == ""


@pytest.fixture(scope="session")
def built_repo(tmp_path_factory):
    """A committed copy of the code with the outputs of the real stages.

    take_a has two clean cameras; in take_b, cam01 has no PTS and cam02 is not a video.
    """
    repo = tmp_path_factory.mktemp("release") / "repo"
    copy_code(repo)

    for take in ("take_a", "take_b"):
        (repo / "data/raw" / take).mkdir(parents=True)
    make_video(repo / "data/raw/take_a/cam01.mp4")
    make_video(repo / "data/raw/take_a/cam02.mp4")
    make_video(repo / "data/raw/take_b/cam01.h264")
    (repo / "data/raw/take_b/cam02.mp4").write_text("not a video")
    run_stages(
        repo,
        "data/raw/take_a/cam01.mp4",
        "data/raw/take_a/cam02.mp4",
        "data/raw/take_b/cam01.h264",
        "data/raw/take_b/cam02.mp4",
    )
    return repo


@pytest.fixture
def release_repo(built_repo, tmp_path):
    """A copy of built_repo to change; the copy keeps the modification times."""
    return shutil.copytree(built_repo, tmp_path / "repo")


def run_pipeline(repo, version, config="configs/pipeline.yaml", *options, env=None):
    return subprocess.run(
        [sys.executable, "-m", "src.pipeline", "run", version, "--config", config, *options],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="session")
def pipeline_repo(tmp_path_factory):
    """A repo where `pipeline run 1.0.0` packaged good and bad samples. Copy it to change it.

    take_a has two clean cameras and lost cam03; in take_b, cam01 has no PTS and cam02 is not
    a video; take_c has a clean camera, and cam02 has another checksum.
    """
    repo = tmp_path_factory.mktemp("pipeline") / "repo"
    copy_code(repo)
    takes = {"take_a": ["cam01", "cam02", "cam03"]}
    takes |= {take: ["cam01", "cam02"] for take in ("take_b", "take_c")}
    # JSON is YAML too
    subset = {"source": "data/raw", "takes": takes}
    (repo / "configs/subset.yaml").write_text(json.dumps(subset))
    git(repo, "commit", "-q", "-am", "Select the test videos")

    raw = repo / "data/raw"
    for take in takes:
        (raw / take).mkdir(parents=True)
    names = ["take_a/cam01.mp4", "take_a/cam02.mp4", "take_a/cam03.mp4", "take_b/cam01.h264"]
    names += ["take_c/cam01.mp4", "take_c/cam02.mp4"]
    for name in names:
        make_video(raw / name)
    (raw / "take_b/cam02.mp4").write_text("not a video")
    names.insert(4, "take_b/cam02.mp4")
    list_videos(repo, *(f"data/raw/{name}" for name in names))
    (raw / "take_a/cam03.mp4").unlink()
    with open(raw / "take_c/cam02.mp4", "ab") as file:
        file.write(b"changed")

    result = run_pipeline(repo, "1.0.0")
    assert result.returncode == 0, result.stdout + result.stderr
    return repo
