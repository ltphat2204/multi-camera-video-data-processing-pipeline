import shutil
import subprocess
import sys

import pytest
from conftest import run_pipeline
from test_release import edit_json, read_table, release_dir
from test_release_check import replace_cells, replace_table
from test_storage_benchmark import contents


def run_compare(repo, a, b):
    return subprocess.run(
        [sys.executable, "-m", "src.pipeline", "compare", str(a), str(b)],
        cwd=repo,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def other(pipeline_repo, tmp_path):
    """A directory with a copy of the release, to change; its videos are not there."""
    shutil.copytree(release_dir(pipeline_repo, "1.0.0"), release_dir(tmp_path, "1.0.0"))
    return tmp_path


def compare(pipeline_repo, other):
    """Compare the release with the changed one; return the exit code and what is printed."""
    releases = release_dir(pipeline_repo, "1.0.0"), release_dir(other, "1.0.0")
    before = [contents(release) for release in releases]
    result = run_compare(pipeline_repo, *releases)
    assert result.stderr == ""
    assert [contents(release) for release in releases] == before
    return result.returncode, result.stdout


def change_manifest(repo, change):
    edit_json(release_dir(repo, "1.0.0") / "manifest.json", change)


def test_second_run_in_another_output_dir_has_the_same_results(pipeline_repo, tmp_path):
    repo = shutil.copytree(pipeline_repo, tmp_path / "repo")
    again = run_pipeline(repo, "1.0.0", "configs/pipeline.yaml", "--output-dir", "outputs/again")
    assert again.returncode == 0, again.stdout + again.stderr

    result = run_compare(repo, "outputs/releases/1.0.0", "outputs/again/releases/1.0.0")

    assert result.returncode == 0, result.stdout + result.stderr
    # Nothing else differs either
    assert len(result.stdout.splitlines()) == 3 and "The same results" in result.stdout


def test_changed_value_names_only_its_table_and_what_else_differs(pipeline_repo, other):
    replace_table(other, "frames", replace_cells(read_table(other, "frames"), "sharpness", [9.5]))
    change_manifest(
        other,
        lambda m: (
            m.update(git_commit="other-commit", created_at="2000-01-01T00:00:00+00:00"),
            m["inputs"].update({"inventory.csv": "other-inventory"}),
            m["configs"].pop("configs/subset.yaml"),
            m["versions"].update(pyarrow="0.0.1"),
        ),
    )

    code, output = compare(pipeline_repo, other)

    assert code == 1
    assert [table for table in ("recordings", "frames", "qa_events", "alignment")
            if f"{table}.parquet" in output] == ["frames"]  # fmt: skip
    for text in ("other-commit", "other-inventory", "configs/subset.yaml", "0.0.1"):
        assert text in output
    assert "created_at" not in output and "2000-01-01" not in output


def test_other_samples_findings_and_exclusions_are_listed(pipeline_repo, other):
    """take_c, which has no finding and no pair of frames, is lost."""
    for name in ("recordings", "frames"):
        table = read_table(other, name)
        rows = [row for row in table.to_pylist() if row["take_id"] != "take_c"]
        replace_table(other, name, table.from_pylist(rows, table.schema))
    events = read_table(other, "qa_events")
    last = events["event_id"][-1].as_py()
    replace_table(other, "qa_events", events.slice(0, len(events) - 1))
    lost = {"take_id": "take_c", "camera_id": "cam01", "reason": "missing_file"}
    change_manifest(other, lambda m: m["excluded"].append(lost))

    code, output = compare(pipeline_repo, other)

    assert code == 1
    lines = output.splitlines()
    for start, end in [
        ("recordings.parquet: take_c/cam01", "only in A"),
        (f"qa_events.parquet: event_id {last}/", "only in A"),
        ("excluded: take_c/cam01/missing_file", "only in B"),
    ]:
        assert len([x for x in lines if x.startswith(start) and x.endswith(end)]) == 1, output


def test_other_commit_and_tools_with_the_same_results_are_only_printed(pipeline_repo, other):
    change_manifest(
        other, lambda m: (m.update(git_commit="other-commit"), m["versions"].update(av="0.0.1"))
    )

    code, output = compare(pipeline_repo, other)

    assert code == 0
    assert "other-commit" in output and "0.0.1" in output


def test_release_from_before_excluded_samples_has_none(pipeline_repo, other, tmp_path):
    change_manifest(other, lambda m: m.pop("excluded"))
    code, output = compare(pipeline_repo, other)
    assert code == 1 and "excluded: take_a/cam03/missing_file only in A" in output

    new = shutil.copytree(tmp_path / "outputs", tmp_path / "new/outputs").parent
    change_manifest(new, lambda m: m.update(excluded=[]))
    result = run_compare(pipeline_repo, release_dir(new, "1.0.0"), release_dir(other, "1.0.0"))
    assert result.returncode == 0, result.stdout + result.stderr


def no_manifest(release):
    (release / "manifest.json").unlink()


def changed_table(release):
    path = release / "frames.parquet"
    path.write_bytes(path.read_bytes()[:-1] + b"?")


def missing_table(release):
    (release / "alignment.parquet").unlink()


@pytest.mark.parametrize(
    "damage, name",
    [
        (shutil.rmtree, "manifest.json"),
        (no_manifest, "manifest.json"),
        (changed_table, "frames.parquet"),
        (missing_table, "alignment.parquet"),
    ],
)
@pytest.mark.parametrize("position", [0, 1])
def test_invalid_release_is_refused(pipeline_repo, other, damage, name, position):
    bad = release_dir(other, "1.0.0")
    damage(bad)
    releases = [release_dir(pipeline_repo, "1.0.0")]
    releases.insert(position, bad)

    result = run_compare(pipeline_repo, *releases)

    assert result.returncode == 1 and result.stdout == ""
    assert str(bad) in result.stderr and name in result.stderr
    assert "Traceback" not in result.stderr
