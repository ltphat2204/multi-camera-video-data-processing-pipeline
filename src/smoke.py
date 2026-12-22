import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import av
import cv2
import pyarrow
import yaml


def require_tools():
    """Print and return the FFmpeg and FFprobe versions, or exit if either cannot run."""
    tools = ["ffmpeg", "ffprobe"]
    missing = [tool for tool in tools if shutil.which(tool) is None]
    if missing:
        sys.exit(
            f"Missing {', '.join(missing)}. "
            "Install FFmpeg 8.1 and add its bin directory to PATH."
        )

    versions = {}
    for tool in tools:
        try:
            output = subprocess.run(
                [tool, "-version"], capture_output=True, text=True, check=True
            ).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            sys.exit(f"Cannot run {tool}: {error}")
        # First line: "<tool> version <version> Copyright ..."
        versions[tool] = output.split()[2]
        print(f"{tool}: {versions[tool]}")
    return versions


def load_config(config_path):
    try:
        return yaml.safe_load(Path(config_path).read_bytes())
    except OSError as error:
        sys.exit(f"Cannot read config {config_path}: {error.strerror}")
    except Exception as error:
        # PyYAML also leaks KeyError, AttributeError, etc.; its messages span several lines
        sys.exit(f"Invalid YAML in {config_path}: {' '.join(str(error).split())}")


def load_videos(config_path):
    config = load_config(config_path)
    videos = config.get("videos") if isinstance(config, dict) else None
    if not (
        isinstance(videos, list)
        and videos
        and all(isinstance(video, str) and video for video in videos)
    ):
        sys.exit(
            f"Invalid config {config_path}: 'videos' must be a non-empty list of paths"
        )
    return videos


def probe_video(video, entries):
    """Return FFprobe's first video stream and format, or raise ValueError."""
    command = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json"]
    command += ["-show_entries", entries, "-i", video]
    result = subprocess.run(
        command, capture_output=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        reason = result.stderr.strip().rpartition("\n")[2].removeprefix(f"{video}: ")
        raise ValueError(f"FFprobe cannot read {video}: {reason}")
    probe = json.loads(result.stdout)
    if not probe["streams"]:
        raise ValueError(f"No video stream in {video}")
    return probe["streams"][0], probe["format"]


def check_video(video):
    """Print the properties of a readable video, or raise ValueError."""
    if not Path(video).is_file():
        raise ValueError(f"Video not found: {video}")

    stream, container = probe_video(
        video, "stream=codec_name,width,height,avg_frame_rate:format=duration"
    )
    probed_size = f"{stream['width']}x{stream['height']}"

    try:
        with av.open(video) as media:
            frame = next(media.decode(video=0), None)
    except av.FFmpegError as error:
        raise ValueError(f"PyAV cannot decode {video}: {error.strerror}")
    if frame is None:
        raise ValueError(f"PyAV cannot decode {video}: no frames")
    if frame.is_corrupt:
        raise ValueError(f"PyAV cannot decode {video}: first frame is corrupt")
    frame_size = f"{frame.width}x{frame.height}"
    if frame_size != probed_size:
        raise ValueError(
            f"Size mismatch in {video}: FFprobe {probed_size}, PyAV {frame_size}"
        )

    print(
        f"{video}: {stream.get('codec_name', 'unknown')}, {probed_size}, "
        f"{stream['avg_frame_rate']} fps, "
        f"{container.get('duration', 'unknown')} s, first frame OK"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    require_tools()
    print(f"PyAV: {av.__version__} (bundled FFmpeg {av.ffmpeg_version_info})")
    print(f"OpenCV: {cv2.__version__}")
    print(f"PyArrow: {pyarrow.__version__}")

    for video in load_videos(args.config):
        try:
            check_video(video)
        except ValueError as error:
            sys.exit(str(error))


if __name__ == "__main__":
    main()
