import math
import sys

import av
import cv2

from src.decoder import decode_frames
from src.smoke import load_config

# Changing it changes every difference, so a threshold holds for one size only
SIZE = (160, 90)
COLUMNS = ["take_id", "camera_id", "frame_index", "timestamp_s", "mean_abs_diff"]


def float_or_none(time):
    return None if time is None else float(time)


def finding(camera, kind, start, end, value=None, severity="error"):
    return {
        "camera_id": camera,
        "type": kind,
        "severity": severity,
        "start_s": float_or_none(start),
        "end_s": float_or_none(end),
        "value": value,
    }


def load_threshold(config_path):
    config = load_config(config_path)
    value = config.get("freeze_threshold") if isinstance(config, dict) else None
    if type(value) not in (int, float) or not 0 < value < math.inf:
        sys.exit(f"Invalid config {config_path}: 'freeze_threshold' must be a number above 0")
    return value


def frame_differences(uri, count):
    """Decode a sample; return the difference of each frame to the one before, and error.

    The differences are None for the first frame. Only two shrunk frames are held.
    """
    differences, previous = [], None
    try:
        for frame in decode_frames(uri):
            gray = frame.to_ndarray(format="gray")
            gray = cv2.resize(gray, SIZE, interpolation=cv2.INTER_AREA)
            differences.append(
                None if previous is None else float(cv2.absdiff(gray, previous).mean())
            )
            previous = gray
    except (av.FFmpegError, IndexError) as error:  # IndexError: no video stream
        return differences, f"PyAV cannot decode {uri}: {error}"
    # The file may have changed, or the decoder stopped early without an error
    if len(differences) != count:
        return differences, f"Decoded {len(differences)} of {count} frames in {uri}"
    return differences, None


def freeze_findings(camera, frames, differences, threshold):
    """Return one suspicion for each run of repeated frames whose time goes on.

    frames are (frame_index, time or None); differences line up with them. The interval
    is half-open: from the first repeated frame to the next differing one. Without such a
    frame it ends one step after the last repeat.
    """
    runs, previous, open_run = [], None, False
    for (_, time), difference in zip(frames, differences):
        advances = time is not None and previous is not None and time > previous
        frozen = advances and difference is not None and difference < threshold
        if frozen:
            if not open_run:
                runs.append([time, None, 0])
            runs[-1][1] = time + (time - previous)
            runs[-1][2] += 1
        elif open_run and advances:
            runs[-1][1] = time
        previous, open_run = time, frozen
    return [
        finding(camera, "freeze", start, end, repeats, "suspicion")
        for start, end, repeats in runs
    ]
