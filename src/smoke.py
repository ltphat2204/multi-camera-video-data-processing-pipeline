import shutil
import subprocess
import sys

import av
import cv2
import pyarrow


def main():
    tools = ["ffmpeg", "ffprobe"]
    missing = [tool for tool in tools if shutil.which(tool) is None]
    if missing:
        sys.exit(
            f"Missing {', '.join(missing)}. "
            "Install FFmpeg 8.1 and add its bin directory to PATH."
        )

    for tool in tools:
        output = subprocess.run(
            [tool, "-version"], capture_output=True, text=True, check=True
        ).stdout
        # First line: "<tool> version <version> Copyright ..."
        print(f"{tool}: {output.split()[2]}")
    print(f"PyAV: {av.__version__} (bundled FFmpeg {av.ffmpeg_version_info})")
    print(f"OpenCV: {cv2.__version__}")
    print(f"PyArrow: {pyarrow.__version__}")


if __name__ == "__main__":
    main()
