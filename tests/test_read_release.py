import json
import shutil
import subprocess
import sys

import pytest
from test_frames import ROOT
from test_release import edit_json, read_manifest, read_table, release_dir, run_release
from test_release_check import replace_cells, replace_table


@pytest.fixture(scope="module")
def built_release(built_repo, tmp_path_factory):
    repo = shutil.copytree(built_repo, tmp_path_factory.mktemp("read") / "repo")
    result = run_release(repo, "build", "1.0.0")
    assert result.returncode == 0, result.stderr
    return release_dir(repo, "1.0.0")


@pytest.fixture
def checkout(built_release, tmp_path):
    """Only a release and the reader, with no code of the pipeline around them."""
    shutil.copytree(built_release, release_dir(tmp_path, "1.0.0"))
    shutil.copy(ROOT / "examples/read_release.py", tmp_path)
    return tmp_path


def run_reader(checkout, *options):
    # -I: neither the current directory nor PYTHONPATH can provide the pipeline
    command = [sys.executable, "-I", "read_release.py", "outputs/releases/1.0.0", "videos"]
    return subprocess.run([*command, *options], cwd=checkout, capture_output=True, text=True)


def read(checkout, *options):
    result = run_reader(checkout, *options)
    assert result.returncode == 0 and result.stderr == "", result.stderr
    return [json.loads(line) for line in result.stdout.splitlines()]


def names(samples):
    return [f"{sample['take_id']}/{sample['camera_id']}" for sample in samples]


def refusal(checkout):
    result = run_reader(checkout)
    assert result.returncode == 1 and result.stdout == ""
    assert "Traceback" not in result.stderr
    return result.stderr


def test_every_sample_has_the_fields_of_the_contract(checkout):
    samples = read(checkout)

    assert names(samples) == ["take_a/cam01", "take_a/cam02", "take_b/cam01", "take_b/cam02"]
    assert samples[0] == {
        "take_id": "take_a",
        "camera_id": "cam01",
        "uri": "data/raw/take_a/cam01.mp4",
        "path": str((checkout / "videos/data/raw/take_a/cam01.mp4").relative_to(checkout)),
        "qa_status": "pass",
        "dataset_version": "1.0.0",
        "timestamp_convention": read_manifest(checkout)["timestamp_convention"],
    }
    assert [sample["qa_status"] for sample in samples] == ["pass", "pass", "fail", "fail"]


def test_filter_never_returns_a_sample_without_a_conclusion(checkout):
    statuses = ["pass", None, "review", "fail"]
    table = replace_cells(read_table(checkout, "recordings"), "qa_status", statuses)
    replace_table(checkout, "recordings", table)

    assert [sample["qa_status"] for sample in read(checkout)] == statuses
    assert names(read(checkout, "--qa-status", "pass")) == ["take_a/cam01"]
    usable = read(checkout, "--qa-status", "pass", "review")
    assert names(usable) == ["take_a/cam01", "take_b/cam01"]
    every = read(checkout, "--qa-status", "pass", "review", "fail")
    assert "take_a/cam02" not in names(every)


def test_release_from_before_excluded_samples_is_read(checkout):
    before = read(checkout)
    edit_json(release_dir(checkout, "1.0.0") / "manifest.json", lambda m: m.pop("excluded"))

    assert read(checkout) == before


def test_unknown_schema_version_is_refused(checkout):
    # Another schema may also have other fields
    change = lambda m: (m.update(schema_version=99), m.pop("files"))  # noqa: E731
    edit_json(release_dir(checkout, "1.0.0") / "manifest.json", change)

    message = refusal(checkout)

    assert "schema_version" in message and "99" in message


def test_table_with_another_checksum_is_refused(checkout):
    path = release_dir(checkout, "1.0.0") / "recordings.parquet"
    path.write_bytes(path.read_bytes() + b"x")

    message = refusal(checkout)

    assert "recordings.parquet" in message and "SHA-256" in message


@pytest.mark.parametrize("name", ["manifest.json", "recordings.parquet"])
def test_missing_file_is_refused(checkout, name):
    (release_dir(checkout, "1.0.0") / name).unlink()

    assert name in refusal(checkout)


@pytest.mark.parametrize(
    "content", [b"{", b"\xff", b"[]", b'{"schema_version": 1}', b'{"schema_version": true}']
)
def test_malformed_manifest_is_refused(checkout, content):
    (release_dir(checkout, "1.0.0") / "manifest.json").write_bytes(content)

    assert "manifest.json" in refusal(checkout)


@pytest.mark.parametrize("uri", ["/videos/cam01.mp4", "C:/cam01.mp4", "data/../../cam01.mp4"])
def test_uri_outside_the_data_root_is_refused(checkout, uri):
    table = replace_cells(read_table(checkout, "recordings"), "uri", [uri])
    replace_table(checkout, "recordings", table)

    message = refusal(checkout)

    assert "take_a/cam01" in message and uri in message
