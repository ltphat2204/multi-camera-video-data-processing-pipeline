import json
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context

import av
import cv2
import psutil

from src.decoder import decode_frames, timestamp_s
from src.inventory import find_error, load_inventory
from src.smoke import require_tools

REPEATS = 3


def read_pyav(video, threaded):
    """Yield the timestamp of each frame after converting it to BGR."""
    for frame in decode_frames(video, threaded):
        # The conversion has its own threads: 0 picks their number automatically
        frame.to_ndarray(format="bgr24", threads=0 if threaded else 1)
        yield timestamp_s(frame)


def read_opencv(video):
    """Yield the timestamp of each frame; OpenCV always converts to BGR."""
    capture = cv2.VideoCapture(video, cv2.CAP_FFMPEG)
    while capture.read()[0]:
        yield capture.get(cv2.CAP_PROP_POS_MSEC) / 1000


MODES = {
    "pyav_single_thread": lambda video: read_pyav(video, threaded=False),
    "pyav_multi_thread": lambda video: read_pyav(video, threaded=True),
    "opencv": read_opencv,
}


def peak_rss_bytes():
    """Return the peak RAM of this process so far, or None where it cannot be measured."""
    # shortcut: peak_wset exists on Windows only, use getrusage to run elsewhere
    return getattr(psutil.Process().memory_info(), "peak_wset", None)


def measure(video, mode):
    """Read a whole video once; runs in its own process so that peak RAM is its own."""
    first = last = None
    count = 0
    start = time.perf_counter()
    try:
        for count, last in enumerate(MODES[mode](video), start=1):
            if count == 1:
                first = last
    except av.FFmpegError as error:  # it does not survive the trip between processes
        raise ValueError(f"{video} after {count} frames: {error.strerror}")
    decode_s = time.perf_counter() - start
    if count == 0:
        raise ValueError(f"no frames in {video}")
    return {
        "frames": count,
        "first_timestamp_s": first,
        "last_timestamp_s": last,
        "decode_s": decode_s,
        "peak_rss_bytes": peak_rss_bytes(),
    }


def measure_median(video, mode):
    runs = []
    for _ in range(REPEATS):
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            runs.append(pool.submit(measure, video, mode).result())
    medians = {
        key: statistics.median(run[key] for run in runs)
        for key in ("decode_s", "peak_rss_bytes")
    }
    return {**runs[0], **medians}


def benchmark(inventory, output_dir):
    require_tools()
    first_cameras = {}
    for row in load_inventory(inventory):
        first_cameras.setdefault(row["take_id"], row)

    results = []
    for row in first_cameras.values():
        sample = f"{row['take_id']}/{row['camera_id']}"
        error = find_error(row)
        if error:
            sys.exit(f"{sample}: {': '.join(error)}")
        for mode in MODES:
            try:
                result = measure_median(row["uri"], mode)
            except (ValueError, BrokenProcessPool) as error:
                sys.exit(f"{sample}: {mode} failed: {error}")
            print(f"{sample}: {mode}: {result['frames']} frames")
            results.append(
                {"take_id": row["take_id"], "camera_id": row["camera_id"]}
                | {"mode": mode, **result}
            )

    output = output_dir / "benchmark.json"
    try:
        output.write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as error:
        sys.exit(f"Cannot write {output}: {error.strerror}")
    print(f"{output}: {len(results)} measurements")
