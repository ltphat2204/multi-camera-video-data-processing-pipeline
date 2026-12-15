import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run_smoke(config, launcher=("-m", "src.smoke"), env=None):
    return subprocess.run(
        [sys.executable, *launcher, "--config", str(config)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_missing_ffmpeg_tools_are_reported(tmp_path):
    result = run_smoke(
        "configs/smoke.yaml", env={**os.environ, "PATH": str(tmp_path)}
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        "Missing ffmpeg, ffprobe. Install FFmpeg 8.1 and add its bin directory to PATH."
    ]


def make_video_config(tmp_path):
    video = tmp_path / "video.mp4"
    source = "testsrc=duration=2:size=320x240:rate=30"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, str(video)], check=True
    )
    config = tmp_path / "smoke.yaml"
    config.write_text(f"videos:\n  - '{video.as_posix()}'\n", encoding="utf-8")
    return config


def test_valid_video_passes(tmp_path):
    result = run_smoke(make_video_config(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "320x240" in result.stdout


def test_size_mismatch_is_reported(tmp_path):
    # Run the real command, with only the width reported by FFprobe changed
    patched_smoke = """
import runpy, subprocess
real_run = subprocess.run
def run(*args, **kwargs):
    result = real_run(*args, **kwargs)
    result.stdout = result.stdout.replace('"width": 320', '"width": 640')
    return result
subprocess.run = run
runpy.run_module("src.smoke", run_name="__main__")
"""
    result = run_smoke(make_video_config(tmp_path), launcher=("-c", patched_smoke))

    assert result.returncode == 1
    [error] = result.stderr.splitlines()
    assert "640x240" in error
    assert "320x240" in error
