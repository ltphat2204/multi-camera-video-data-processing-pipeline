import hashlib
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


def run_stages(repo, *uris, damage=None):
    """List these videos, data/raw/<take>/<camera>.*, and run every stage on them.

    damage() runs in between, to change videos after their checksum is listed.
    """
    lines = ["take_id,camera_id,uri,sha256"]
    for uri in uris:
        sha256 = hashlib.sha256((repo / uri).read_bytes()).hexdigest()
        lines.append(f"{uri.split('/')[2]},{uri.split('/')[3][:5]},{uri},{sha256}")
    (repo / "data/inventory.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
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
    ignore = shutil.ignore_patterns("__pycache__")
    for name in ("src", "configs"):
        shutil.copytree(ROOT / name, repo / name, ignore=ignore)
    for name in (".gitignore", ".gitattributes"):
        shutil.copy(ROOT / name, repo)
    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "Copy the code")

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
