import shutil

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
from test_release import digest, edit_json, read_table, release_dir, run_release
from test_storage_benchmark import contents


@pytest.fixture(scope="module")
def checkout(built_repo, tmp_path_factory):
    """A release with its videos and the code, but no inventory and no Git repository."""
    repo = shutil.copytree(built_repo, tmp_path_factory.mktemp("check") / "repo")
    result = run_release(repo, "build", "1.0.0")
    assert result.returncode == 0, result.stderr
    target = repo.parent / "checkout"
    for name in ("src", "data/raw", "outputs/releases"):
        shutil.copytree(repo / name, target / name)
    return target


@pytest.fixture
def released(checkout, tmp_path):
    return shutil.copytree(checkout, tmp_path / "checkout")


def replace_table(repo, name, table):
    """Write another table and describe it in the release manifest, as a wrong build would."""
    path = release_dir(repo, "1.0.0") / f"{name}.parquet"
    pq.write_table(table, path)
    entry = {"rows": len(table), "bytes": path.stat().st_size, "sha256": digest(path)}
    edit_json(path.with_name("manifest.json"), lambda m: m["files"].update({path.name: entry}))


def replace_cells(table, column, cells):
    """Return the table with other values in the first rows of a column."""
    index = table.schema.get_field_index(column)
    field = table.schema.field(index)
    values = pa.array(cells + table[column].to_pylist()[len(cells) :], field.type)
    return table.set_column(index, field, values)


def problems(repo):
    """Run the check on a bad release and return the problems it printed."""
    before = contents(repo)
    result = run_release(repo, "check", "1.0.0")
    assert result.returncode == 1 and result.stderr == ""
    assert {k: v for k, v in contents(repo).items() if "__pycache__" not in k} == {
        k: v for k, v in before.items() if "__pycache__" not in k
    }
    *lines, summary = result.stdout.splitlines()
    assert summary.endswith(f": {len(lines)} problems")
    return lines


def test_intact_release_passes_and_nothing_is_written(released):
    before = contents(released / "outputs")

    result = run_release(released, "check", "1.0.0")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "intact" in result.stdout
    assert contents(released / "outputs") == before


def test_release_from_before_excluded_samples_passes(released):
    edit_json(release_dir(released, "1.0.0") / "manifest.json", lambda m: m.pop("excluded"))

    result = run_release(released, "check", "1.0.0")

    assert result.returncode == 0, result.stdout + result.stderr


def test_excluded_sample_in_the_recordings_is_reported(released):
    excluded = [
        {"take_id": "take_a", "camera_id": "cam02", "reason": "missing_file"},
        {"take_id": "take_a", "camera_id": "cam09", "reason": "missing_file"},
    ]
    path = release_dir(released, "1.0.0") / "manifest.json"
    edit_json(path, lambda m: m.update(excluded=excluded))

    [problem] = problems(released)

    assert "take_a/cam02" in problem and "excluded" in problem


def test_every_changed_or_missing_file_is_reported_at_once(released):
    release = release_dir(released, "1.0.0")
    (release / "frames.parquet").write_bytes(b"not a table")
    (release / "qa_events.parquet").unlink()
    alignment = release / "alignment.parquet"
    alignment.write_bytes(alignment.read_bytes()[:-100])
    dictionary = release / "data_dictionary.md"
    dictionary.write_bytes(dictionary.read_bytes().replace(b"Schema", b"schema", 1))
    # Same bytes as recorded, but another number of rows
    edit_json(
        release / "manifest.json", lambda m: m["files"]["recordings.parquet"].update(rows=5)
    )
    (released / "data/raw/take_a/cam01.mp4").write_bytes(b"changed")
    (released / "data/raw/take_a/cam02.mp4").unlink()

    lines = problems(released)

    expected = [
        ("frames.parquet", "bytes,"), ("frames.parquet", "SHA-256"),
        ("frames.parquet", "cannot read"), ("qa_events.parquet", "missing"),
        ("alignment.parquet", "bytes,"), ("alignment.parquet", "SHA-256"),
        ("alignment.parquet", "cannot read"), ("data_dictionary.md", "SHA-256"),
        ("recordings.parquet", "4 rows"), ("take_a/cam01", "SHA-256"),
        ("take_a/cam02", "missing"),
    ]  # fmt: skip
    for name, reason in expected:
        assert len([line for line in lines if name in line and reason in line]) == 1, lines
    assert len(lines) == len(expected)


def test_schema_change_is_reported_without_hiding_other_problems(released):
    frames = read_table(released, "frames")
    frames = pa.concat_tables([frames, frames.slice(3, 1)])
    frames = frames.set_column(4, "time_base", pa.array([1] * len(frames)))
    replace_table(released, "frames", frames.append_column("extra", frames["pts"]))
    events = read_table(released, "qa_events")
    replace_table(released, "qa_events", events.select(events.column_names[::-1]))
    # Only the nullability changes; the empty URI is not a video to look for
    recordings = read_table(released, "recordings")
    uris = pa.array([None, *recordings["uri"].to_pylist()[1:]])
    replace_table(released, "recordings", recordings.set_column(2, "uri", uris))

    recordings, frames, events, duplicate = problems(released)

    assert "recordings.parquet: schema" in recordings and "uri" in recordings
    assert "frames.parquet: schema" in frames and "extra" in frames and "time_base" in frames
    assert "sharpness" not in frames
    assert "qa_events.parquet: schema" in events and "order" in events
    assert "duplicate" in duplicate and "take_a/cam01/3" in duplicate


def test_duplicate_keys_are_reported(released):
    for name in ("recordings", "frames", "qa_events"):
        table = read_table(released, name)
        replace_table(released, name, pa.concat_tables([table, table.slice(0, 1)]))
    # The same reference frame and camera, but another frame of that camera
    alignment = read_table(released, "alignment")
    matched = alignment.filter(pc.field("status") == "matched")
    again = replace_cells(matched.slice(0, 1), "frame_index", [9])
    # Rows without a reference frame are not duplicates of each other
    unmatched = alignment.filter(pc.field("reference_frame_index").is_null())
    assert len(unmatched) > 1
    replace_table(released, "alignment", pa.concat_tables([alignment, again]))

    lines = problems(released)

    assert [line.split(": ")[0] for line in lines] == [
        "recordings.parquet", "frames.parquet", "qa_events.parquet", "alignment.parquet",
    ]  # fmt: skip
    assert all("duplicate" in line for line in lines)
    assert "take_a/cam01/0/cam02" in lines[3]


def test_references_to_unknown_samples_and_frames_are_reported(released):
    frames = read_table(released, "frames")
    # Both the sample and, for the alignment, its frame are gone
    frames = replace_cells(frames, "take_id", ["take_x", "take_x"])
    replace_table(released, "frames", frames)
    events = read_table(released, "qa_events")
    replace_table(released, "qa_events", replace_cells(events, "camera_id", ["cam09"]))
    alignment = read_table(released, "alignment")
    assert alignment["reference_camera_id"][0].as_py() == "cam01"
    replace_table(released, "alignment", replace_cells(alignment, "frame_index", [99]))

    lines = problems(released)

    expected = [
        ("frames.parquet", "take_x/cam01"), ("qa_events.parquet", "take_b/cam09"),
        ("alignment.parquet", "take_a/cam01/0"), ("alignment.parquet", "take_a/cam01/1"),
        ("alignment.parquet", "take_a/cam02/99"),
    ]  # fmt: skip
    assert len(lines) == len(expected), lines
    for line, (name, reference) in zip(lines, expected):
        assert line.startswith(name) and reference in line and "not in" in line


def test_uri_outside_the_data_root_is_reported_and_not_read(released):
    video = released / "data/raw/take_a/cam01.mp4"
    uris = [video.as_posix(), "data/../data/raw/take_a/cam02.mp4", "a\nb\0"]
    table = read_table(released, "recordings")
    replace_table(released, "recordings", replace_cells(table, "uri", uris))

    first, second, third = problems(released)

    assert "take_a/cam01" in first and "relative" in first
    assert "take_a/cam02" in second and "relative" in second
    assert "take_b/cam01" in third and "missing" in third


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.pop("files"),
        lambda m: m.update(files=[]),
        lambda m: m["files"].pop("frames.parquet"),
        lambda m: m["files"].update({"../x": m["files"]["frames.parquet"]}),
        lambda m: m["files"].update({"frames.parquet": 3}),
        lambda m: m["files"]["frames.parquet"].pop("rows"),
        lambda m: m["files"]["frames.parquet"].update(bytes="12"),
        lambda m: m["files"]["data_dictionary.md"].update(sha256=None),
        lambda m: m.update(schema_version=True),
        lambda m: m.pop("git_commit"),
        lambda m: m.update(excluded=None),
        lambda m: m.update(excluded={}),
        lambda m: m.update(excluded=["take_a/cam09"]),
        lambda m: m.update(excluded=[{"take_id": "take_a", "camera_id": "cam09"}]),
        lambda m: m.update(excluded=[{"take_id": "take_a", "camera_id": 9, "reason": "x"}]),
    ],
)
def test_malformed_manifest_stops_the_check(released, change):
    edit_json(release_dir(released, "1.0.0") / "manifest.json", change)
    assert_stopped(released)


@pytest.mark.parametrize("content", [None, b"", b"[]", b"\xff{", b"[" * 100_000])
def test_missing_or_unreadable_manifest_stops_the_check(released, content):
    path = release_dir(released, "1.0.0") / "manifest.json"
    path.unlink()
    if content is not None:
        path.write_bytes(content)
    assert_stopped(released)


def assert_stopped(repo):
    result = run_release(repo, "check", "1.0.0")
    assert result.returncode == 1 and result.stdout == ""
    assert "manifest.json" in result.stderr and "Traceback" not in result.stderr


def test_manifest_of_another_version_is_reported(released):
    path = release_dir(released, "1.0.0") / "manifest.json"
    edit_json(path, lambda m: m.update(dataset_version="2.0.0", schema_version=99))

    dataset, schema = problems(released)

    assert "2.0.0" in dataset and "99" in schema
