import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
from test_release import release_dir, run_release

FORMATS = ["csv", "parquet", "parquet_by_take"]


def contents(directory):
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_benchmark_measures_every_format_at_both_scales(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    before = contents(release_repo / "outputs")
    directories = sorted((release_repo / "outputs").iterdir())

    result = run_release(release_repo, "benchmark", "1.0.0")

    assert result.returncode == 0, result.stderr
    # Nothing but the result is new: the release is intact and the temporary files are gone
    output = release_repo / "outputs/storage_benchmark.json"
    after = contents(release_repo / "outputs")
    del after["storage_benchmark.json"]
    assert after == before
    assert sorted((release_repo / "outputs").iterdir()) == sorted([*directories, output])

    assert b"\r" not in output.read_bytes()
    report = json.loads(output.read_bytes())
    assert report["dataset_version"] == "1.0.0"
    assert report["table"] == "frames"
    assert report["repeats"] >= 3
    assert "cache" in report["file_cache"]
    assert report["environment"].keys() == {
        "platform", "processor", "logical_cpus", "memory_bytes", "python", "pyarrow",
    }  # fmt: skip
    real, replicated = report["scales"]
    # take_a has 20 frames and take_b has 10; each copy has takes of its own
    sizes = ("replicated", "copies", "rows", "takes", "filtered_rows")
    assert [real[key] for key in sizes] == [False, 1, 30, 2, 20]
    assert [replicated[key] for key in sizes] == [True, 200, 6000, 400, 20]
    for scale in (real, replicated):
        assert list(scale["formats"]) == FORMATS
        for measures in scale["formats"].values():
            assert measures.keys() == {
                "files", "bytes", "read_all_s", "read_two_columns_s", "filter_take_s",
            }  # fmt: skip
            assert all(value > 0 for value in measures.values())
        files = [scale["formats"][name]["files"] for name in FORMATS]
        assert files == [1, 1, scale["takes"]]


def test_formats_that_return_different_data_are_not_measured(release_repo):
    assert run_release(release_repo, "build", "1.0.0").returncode == 0
    path = release_dir(release_repo, "1.0.0") / "frames.parquet"
    frames = pq.read_table(path)
    # NaN never equals itself, and a release never has one
    index = frames.schema.get_field_index("brightness")
    broken = pa.array([float("nan")] * len(frames))
    pq.write_table(frames.set_column(index, frames.schema.field(index), broken), path)
    before = contents(release_repo / "outputs")

    result = run_release(release_repo, "benchmark", "1.0.0")

    assert result.returncode == 1
    assert "csv" in result.stderr and "different data" in result.stderr
    assert "Traceback" not in result.stderr
    assert contents(release_repo / "outputs") == before
    assert not list((release_repo / "outputs").glob(".tmp-*"))


def test_missing_or_unusable_release_is_refused(tmp_path):
    arguments = ["benchmark", "1.0.0", "--output-dir", str(tmp_path)]
    result = run_release(None, *arguments)
    assert result.returncode == 1
    assert "frames.parquet" in result.stderr and "Traceback" not in result.stderr

    path = tmp_path / "releases/1.0.0/frames.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.table({"take_id": ["take_a"]}), path)
    result = run_release(None, *arguments)
    assert result.returncode == 1
    assert "schema" in result.stderr and "Traceback" not in result.stderr
    assert not (tmp_path / "storage_benchmark.json").exists()
