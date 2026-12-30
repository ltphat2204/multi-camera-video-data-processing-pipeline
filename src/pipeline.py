import argparse
import json
import shutil
import signal
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import UTC, datetime
from multiprocessing import active_children, get_context
from pathlib import Path

import psutil
import pyarrow.parquet as pq

from src import frames, release, temporal, visual
from src.benchmark import peak_rss_bytes
from src.check import load_entries, load_frames
from src.freeze import load_threshold
from src.inventory import file_digest, load_inventory, load_subset
from src.release_compare import compare
from src.release_tables import TEMPORAL_CONFIG, VISUAL_CONFIG
from src.smoke import load_config, require_tools
from src.storage_benchmark import describe_machine

REPORT = "pipeline_report.json"
MEASUREMENT = {
    "file_cache": (
        "The operating system's file cache was not controlled: a stage may read a file "
        "faster because an earlier stage or run has read it"
    ),
    "peak_rss": (
        "Measured inside the process of each stage, on Windows only; includes the loaded "
        "libraries, but not the FFprobe processes that a stage starts"
    ),
}


def load_pipeline_config(path):
    config = load_config(path)
    required, optional = {"inventory", "output_dir"}, {"subset"}
    if not (
        isinstance(config, dict)
        and required <= config.keys() <= required | optional
        and all(isinstance(value, str) and value for value in config.values())
    ):
        sys.exit(
            f"Invalid config {path}: needs the paths 'inventory' and 'output_dir', "
            "may have the path 'subset', and nothing else"
        )
    return config


def check_subset(rows, inventory, subset):
    """Exit unless the inventory lists exactly the samples of the subset config."""
    _, takes = load_subset(subset)
    selected = {f"{take}/{camera}" for take, cameras in takes.items() for camera in cameras}
    listed = {f"{row['take_id']}/{row['camera_id']}" for row in rows}
    if listed != selected:
        sys.exit(
            f"{inventory} does not list the samples of {subset}: "
            f"extra {', '.join(sorted(listed - selected)) or 'none'}; "
            f"missing {', '.join(sorted(selected - listed)) or 'none'}"
        )


def describe_exception(error):
    """Print the traceback of an unexpected exception and return it as one line."""
    traceback.print_exception(error)
    return f"{type(error).__name__}: {error}"


def run_stage(main, arguments):
    """Run a stage command in this process.

    Return its exit code, or why it stopped as text, and the peak RAM of this process.
    """
    sys.argv[1:] = arguments
    code = 0
    try:
        main()
    except SystemExit as stop:
        code = stop.code or 0
        if isinstance(code, str):
            print(code, file=sys.stderr)
    except Exception as error:
        code = describe_exception(error)
    return code, peak_rss_bytes()


def run_in_own_process(main, arguments):
    """Like run_stage, but in a new process, so that its peak RAM is its own."""
    try:
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            return pool.submit(run_stage, main, arguments).result()
    except BrokenProcessPool:
        return "its process was terminated", None
    except KeyboardInterrupt:
        return "interrupted", None


def file_states(directory):
    """Return {path: (modification time, size)} of every file under a directory."""
    states = {}
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                stat = path.stat()
                states[path] = stat.st_mtime_ns, stat.st_size
        except OSError:
            pass  # A file that goes away meanwhile must not stop the pipeline
    return states


def measure_volume(output_dir):
    """Return how much video the stages of this run read, from the frame manifest."""
    samples = load_frames(output_dir / "frames.csv", frames.COLUMNS)
    streams = load_entries(output_dir / "streams.json", list)
    durations = [streams[sample]["duration_s"] for sample in samples]
    known = [duration for duration in durations if duration is not None]
    return {
        "frames": sum(map(len, samples.values())),
        "video_s": sum(known) if known or not durations else None,
        "samples_without_duration": len(durations) - len(known),
    }


def measures(wall_s, volume, peak, written):
    """Return the measures of a stage or of the run; volume is what it read, None if unknown."""
    count, video_s = (volume["frames"], volume["video_s"]) if volume else (None, None)
    return {
        "wall_s": wall_s,
        "frames_per_s": None if count is None else count / wall_s,
        # The same as seconds of video per second
        "video_hours_per_hour": None if video_s is None else video_s / wall_s,
        "peak_rss_bytes": peak,
        "written_bytes": written,
    }


def measure_run(started, stages, volume, completed):
    """Return the performance section: what the run read, and the measures of all of it."""
    peaks = [stage["peak_rss_bytes"] for stage in stages]
    whole = measures(
        time.perf_counter() - started,
        volume if completed else None,
        None if None in peaks else max(peaks, default=None),
        sum(stage["written_bytes"] for stage in stages),
    )
    unknown = {"frames": None, "video_s": None, "samples_without_duration": None}
    return (volume or unknown) | {"pipeline": whole}


def summarise_qa(release_dir):
    """Count the verdicts and the findings of a release."""
    statuses = pq.read_table(release_dir / "recordings.parquet")["qa_status"].to_pylist()
    counts = Counter(status or "no_verdict" for status in statuses)
    events = pq.read_table(release_dir / "qa_events.parquet", columns=["event_id", "type"])
    # A finding of a pair of cameras has two rows with the same event_id
    findings = {row["event_id"]: row["type"] for row in events.to_pylist()}
    manifest = json.loads((release_dir / "manifest.json").read_bytes())
    return {
        "samples": len(statuses),
        "samples_by_status": {
            status: counts[status] for status in ("pass", "review", "fail", "no_verdict")
        },
        "findings_by_type": dict(sorted(Counter(findings.values()).items())),
        "excluded": manifest["excluded"],
    }


def write_report(path, report):
    try:
        path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as error:
        sys.exit(f"Cannot write {path}: {error.strerror}")


def run(version, config_path, output_dir):
    started = time.perf_counter()
    # Everything that can be refused is refused here, before the long decoding
    config = load_pipeline_config(config_path)
    inventory, subset = config["inventory"], config.get("subset")
    output_dir = output_dir or Path(config["output_dir"])
    release_dir = release.new_release(version, output_dir)
    tools = require_tools()
    configs = [config_path, TEMPORAL_CONFIG, VISUAL_CONFIG, *([subset] if subset else [])]
    commit = release.committed_head(configs)
    load_threshold(TEMPORAL_CONFIG)
    visual.load_thresholds(VISUAL_CONFIG)
    rows = load_inventory(inventory)
    release.check_uris(rows)
    if subset:
        check_subset(rows, inventory, subset)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        inventory_sha256 = file_digest(inventory, "sha256")
    except OSError as error:
        sys.exit(f"Cannot use {error.filename}: {error.strerror}")

    results = ["--output-dir", str(output_dir)]
    samples = ["--inventory", inventory, *results]
    package = ["--pipeline-config", config_path, "--expected-commit", commit]
    package += ["--subset-config", subset] if subset else []
    # The last value: exit code 1 means that the results are complete, with bad samples
    stages = [
        ("frames build", frames.main, ["build", *samples], True),
        ("temporal build", temporal.main, ["build", *samples], True),
        ("visual build", visual.main, ["build", *samples], True),
        ("release build", release.main, ["build", version, *samples, *package], False),
        ("release check", release.main, ["check", version, *results], False),
    ]
    report = {
        "dataset_version": version,
        "status": "running",
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": commit,
        "config": Path(config_path).as_posix(),
        "subset": Path(subset).as_posix() if subset else None,
        "inventory": {"path": Path(inventory).as_posix(), "sha256": inventory_sha256},
        "environment": describe_machine()
        | {
            "physical_cpus": psutil.cpu_count(logical=False),
            "versions": release.tool_versions(tools),
        },
        "measurement": MEASUREMENT,
        "stages": [],
        "stopped": None,
        "performance": None,
        "qa": None,
    }
    path = output_dir / REPORT
    volume, name, may_have_made_release = None, stages[0][0], False
    try:
        for name, main, arguments, may_have_bad_samples in stages:
            # Before each stage too: a killed pipeline must not leave the report of an earlier run
            write_report(path, report)
            print(f"== {name}", flush=True)
            if name == "release build":
                # Another command may have made it since the start, and then it is not ours
                release.new_release(version, output_dir)
                may_have_made_release = True
            before = file_states(output_dir)
            stage_started = time.perf_counter()
            code, peak = run_in_own_process(main, arguments)
            wall_s = time.perf_counter() - stage_started
            written = sum(
                state[1]
                for file, state in file_states(output_dir).items()
                if before.get(file) != state
            )
            if code == 0:
                outcome = "completed"
            elif code == 1 and may_have_bad_samples:
                outcome = "completed_with_errors"
            else:
                outcome = "stopped"
            read = None if outcome == "stopped" else volume
            stage = {"stage": name, "outcome": outcome} | measures(wall_s, read, peak, written)
            report["stages"].append(stage)
            if outcome == "stopped":
                if name == "release check" and code == 1:
                    code = "the release has problems, printed above"
                sys.exit(code if isinstance(code, str) else f"exit code {code}")
            if name == "frames build":
                volume = measure_volume(output_dir)
                stage |= measures(wall_s, volume, peak, written)
        report |= {"status": "completed", "qa": summarise_qa(release_dir)}
        report["performance"] = measure_run(started, report["stages"], volume, True)
        write_report(path, report)
        print(f"{path}: version {version} is complete", flush=True)
    except BaseException as error:  # Ctrl+C too: a release is only kept with exit code 0
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # A second one must not stop the cleanup
        for process in active_children():  # It could still make the release
            process.kill()
            process.join()
        not_removed = ""
        if may_have_made_release and release_dir.exists():
            try:
                shutil.rmtree(release_dir)
            except OSError as failure:
                not_removed = f"; cannot remove {release_dir}: {failure.strerror}"
        if isinstance(error, SystemExit):
            reason = error.code
        elif isinstance(error, KeyboardInterrupt):
            reason = "interrupted"
        else:
            reason = describe_exception(error)
        reason += not_removed
        print(f"{name} stopped: {reason}", file=sys.stderr)
        report |= {
            "status": "stopped",
            "stopped": {"stage": name, "reason": reason},
            "performance": measure_run(started, report["stages"], volume, False),
            "qa": None,
        }
        write_report(path, report)
        sys.exit(f"Report: {path}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("run", help="make a checked release from an inventory")
    command.add_argument("version", help="MAJOR.MINOR.PATCH")
    command.add_argument("--config", default="configs/pipeline.yaml")
    command.add_argument("--output-dir", type=Path, help="instead of the one in the config")
    command = commands.add_parser("compare", help="tell whether two releases have the same results")
    command.add_argument("a", type=Path, help="directory of a release")
    command.add_argument("b", type=Path, help="directory of another release")
    args = parser.parse_args()
    # Windows pipes may use a code page that cannot encode every video path
    sys.stdout.reconfigure(errors="backslashreplace")

    if args.command == "compare":
        compare(args.a, args.b)
    else:
        run(args.version, args.config, args.output_dir)


if __name__ == "__main__":
    main()
