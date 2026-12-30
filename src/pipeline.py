import argparse
import json
import shutil
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import UTC, datetime
from multiprocessing import get_context
from pathlib import Path

from src import frames, release, temporal, visual
from src.freeze import load_threshold
from src.inventory import file_digest, load_inventory, load_subset
from src.release_compare import compare
from src.release_tables import TEMPORAL_CONFIG, VISUAL_CONFIG
from src.smoke import load_config, require_tools

REPORT = "pipeline_report.json"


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


def run_stage(main, arguments):
    """Run a stage command in this process; return its exit code, or why it stopped as text."""
    sys.argv[1:] = arguments
    try:
        main()
    except SystemExit as stop:
        if isinstance(stop.code, str):
            print(stop.code, file=sys.stderr)
        return stop.code or 0
    except Exception as error:
        traceback.print_exc()
        return f"{type(error).__name__}: {error}"
    return 0


def run_in_own_process(main, arguments):
    """Like run_stage, but in a new process, so that its peak RAM is its own."""
    try:
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            return pool.submit(run_stage, main, arguments).result()
    except BrokenProcessPool:
        return "its process was terminated"
    except KeyboardInterrupt:
        return "interrupted"


def write_report(path, report):
    try:
        path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as error:
        sys.exit(f"Cannot write {path}: {error.strerror}")


def run(version, config_path, output_dir):
    # Everything that can be refused is refused here, before the long decoding
    config = load_pipeline_config(config_path)
    inventory, subset = config["inventory"], config.get("subset")
    output_dir = output_dir or Path(config["output_dir"])
    release_dir = release.new_release(version, output_dir)
    require_tools()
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
        "stages": [],
        "stopped": None,
    }
    path = output_dir / REPORT
    for name, main, arguments, may_have_bad_samples in stages:
        # Before each stage too: a killed pipeline must not leave the report of an earlier run
        write_report(path, report)
        print(f"== {name}", flush=True)
        code = run_in_own_process(main, arguments)
        if code == 0:
            outcome = "completed"
        elif code == 1 and may_have_bad_samples:
            outcome = "completed_with_errors"
        else:
            outcome = "stopped"
        report["stages"].append({"stage": name, "outcome": outcome})
        if outcome == "stopped":
            reason = code if isinstance(code, str) else f"exit code {code}"
            if name == "release check":
                if code == 1:
                    reason = "the release has problems, printed above"
                # This run made it, and nothing may use a release that was not checked
                try:
                    shutil.rmtree(release_dir)
                except OSError as error:
                    reason += f"; cannot remove {release_dir}: {error.strerror}"
            report |= {"status": "stopped", "stopped": {"stage": name, "reason": reason}}
            write_report(path, report)
            sys.exit(f"{name} stopped: {reason}\nReport: {path}")
    report["status"] = "completed"
    write_report(path, report)
    print(f"{path}: version {version} is complete")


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
