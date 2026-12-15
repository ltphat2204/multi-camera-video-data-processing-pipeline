import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_missing_ffmpeg_tools_are_reported(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "src.smoke"],
        cwd=ROOT,
        env={**os.environ, "PATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        "Missing ffmpeg, ffprobe. Install FFmpeg 8.1 and add its bin directory to PATH."
    ]
