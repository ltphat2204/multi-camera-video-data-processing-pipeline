import csv
import json
import subprocess
import sys
from fractions import Fraction

from src.inspection import inspect_video
from src.inventory import load_inventory
from src.smoke import require_tools


def read_csv(path, columns, parse):
    """Return parse(row) of every row of a CSV with exactly these columns."""
    try:
        with open(path, encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != columns:
                sys.exit(f"Invalid {path}: columns must be {','.join(columns)}")
            rows = []
            for row in reader:
                try:
                    if None in row or None in row.values():
                        raise ValueError("wrong number of cells")
                    rows.append(parse(row))
                except ValueError as error:
                    sys.exit(f"Invalid {path}: line {reader.line_num}: {error}")
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (UnicodeDecodeError, csv.Error) as error:
        sys.exit(f"Cannot read {path}: {error}")
    return rows


def load_frames(path, columns):
    """Read the frame manifest rows of each sample, in file order."""

    def parse(frame):
        int(frame["frame_index"]), int(frame["pts"] or 0)
        float(frame["timestamp_s"] or 0)
        return frame

    samples = {}
    for frame in read_csv(path, columns, parse):
        sample = frame["take_id"], frame["camera_id"]
        samples.setdefault(sample, []).append(frame)
    return samples


def load_entries(path, kind, key=None):
    """Read the JSON entry of each sample; kind is the expected type of the content."""
    try:
        content = json.loads(path.read_bytes())
        if not isinstance(content, kind):
            raise TypeError(f"expected a {kind.__name__}")
        entries = content[key] if key else content
        samples = {(entry["take_id"], entry["camera_id"]): entry for entry in entries}
    except OSError as error:
        sys.exit(f"Cannot read {path}: {error.strerror}")
    except (ValueError, TypeError, KeyError) as error:
        sys.exit(f"Invalid {path}: {error!r}")
    if len(samples) != len(entries):
        sys.exit(f"Invalid {path}: duplicate sample")
    return samples


def probe_pts(video):
    """Return the PTS of each frame FFprobe decodes, in presentation order."""
    command = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json"]
    command += ["-show_entries", "frame=pts", "-i", video]
    # The exit code says nothing: FFprobe returns 0 after reading past damaged data
    output = subprocess.run(command, capture_output=True).stdout
    return [frame.get("pts") for frame in json.loads(output).get("frames", [])]


def find_problems(uri, frames, stream):
    """Yield each way the artifacts of a good sample differ from FFprobe."""
    try:
        metadata, pts = inspect_video(uri), probe_pts(uri)
    except ValueError as error:
        yield str(error)
        return

    if stream is None:
        yield "not in streams.json"
    else:
        for key, right in metadata.items():
            if key not in stream:
                yield f"{key} is missing in streams.json"
            elif stream[key] != right:
                yield f"{key} is {stream[key]!r} in streams.json, {right!r} in FFprobe"

    if len(frames) != len(pts):
        yield f"{len(frames)} frames in the frame manifest, {len(pts)} in FFprobe"
        return
    if None in pts:
        yield f"{pts.count(None)} frames without PTS, but not in the report"
        return

    time_base = metadata["time_base"]
    # As text, in the form build writes them: no tolerance
    expected = [
        {
            "uri": uri,
            "stream_id": str(metadata["stream_id"]),
            "frame_index": str(index),
            "pts": str(value),
            "time_base": time_base,
            "timestamp_s": str(float(value * Fraction(time_base))),
        }
        for index, value in enumerate(pts)
    ]
    for column in expected[0]:
        wrong = [
            (index, frame[column], right[column])
            for index, (frame, right) in enumerate(zip(frames, expected))
            if frame[column] != right[column]
        ]
        if wrong:
            index, value, right = wrong[0]
            yield (
                f"{column} differs in {len(wrong)} of {len(frames)} frames, "
                f"first in frame {index}: {value!r}, expected {right!r}"
            )


def check(inventory, output_dir, columns):
    require_tools()
    uris = {
        (row["take_id"], row["camera_id"]): row["uri"]
        for row in load_inventory(inventory)
    }
    frames = load_frames(output_dir / "frames.csv", columns)
    streams = load_entries(output_dir / "streams.json", list)
    errors = load_entries(output_dir / "frames_report.json", dict, "errors")

    differing = 0
    for sample in {**uris, **frames, **streams, **errors}:
        if sample not in uris:
            problems = ["in the artifacts but not in the inventory"]
        elif sample in errors:  # FFprobe may read past the damage, so do not compare
            problems = []
        elif sample not in frames:
            problems = ["in neither the frame manifest nor the report"]
        else:
            problems = find_problems(uris[sample], frames[sample], streams.get(sample))
        problems = list(problems)
        for problem in problems:
            print(f"{sample[0]}/{sample[1]}: {problem}")
        differing += bool(problems)

    print(f"{output_dir}: {len(uris)} samples in the inventory, {differing} differing")
    if differing:
        sys.exit(1)
