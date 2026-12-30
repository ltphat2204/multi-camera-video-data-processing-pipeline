import json
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from src.inventory import file_digest, in_data_root
from src.schema import SCHEMA_VERSION, TABLES, arrow_schema

MANIFEST = "manifest.json"
MANIFEST_FIELDS = {
    "dataset_version": str,
    "schema_version": int,
    "created_at": str,
    "git_commit": str,
    "source": dict,
    "timestamp_convention": str,
    "configs": dict,
    "inputs": dict,
    "versions": dict,
    "files": dict,
}
EXCLUDED_FIELDS = {"take_id": str, "camera_id": str, "reason": str}
TABLE_FIELDS = {"rows": int, "bytes": int, "sha256": str}
FILES = {f"{name}.parquet": TABLE_FIELDS for name in TABLES} | {
    "data_dictionary.md": {"bytes": int, "sha256": str}
}
SAMPLE = ["take_id", "camera_id"]
FRAME = [*SAMPLE, "frame_index"]
REFERENCE = ["take_id", "reference_camera_id", "reference_frame_index"]
# (table, columns, table they refer to); a row whose last column is null refers to nothing
REFERENCES = [
    ("frames", SAMPLE, "recordings"),
    ("qa_events", SAMPLE, "recordings"),
    ("alignment", REFERENCE[:2], "recordings"),
    ("alignment", SAMPLE, "recordings"),
    ("alignment", REFERENCE, "frames"),
    ("alignment", FRAME, "frames"),
]


def has_fields(value, fields):
    # type() and not isinstance(): a bool is an int
    return isinstance(value, dict) and all(
        type(value.get(name)) is kind for name, kind in fields.items()
    )


def load_manifest(path):
    try:
        manifest = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError) as error:
        sys.exit(f"Cannot read {path}: {error}")
    if not has_fields(manifest, MANIFEST_FIELDS):
        fields = ", ".join(f"{name} ({kind.__name__})" for name, kind in MANIFEST_FIELDS.items())
        sys.exit(f"Invalid {path}: needs {fields}")
    # Releases made before samples could be excluded do not have this field
    excluded = manifest.get("excluded", [])
    if type(excluded) is not list or not all(
        has_fields(entry, EXCLUDED_FIELDS) for entry in excluded
    ):
        sys.exit(f"Invalid {path}: each entry of excluded needs {', '.join(EXCLUDED_FIELDS)}")
    if manifest["files"].keys() != FILES.keys():
        sys.exit(f"Invalid {path}: files must be {', '.join(FILES)}")
    for name, fields in FILES.items():
        if not has_fields(manifest["files"][name], fields):
            sys.exit(f"Invalid {path}: {name} needs {', '.join(fields)}")
    return manifest


def check_file(path, expected):
    """Yield how a file differs from its entry in the release manifest."""
    if not path.is_file():
        yield "missing"
        return
    try:
        size, sha256 = path.stat().st_size, file_digest(path, "sha256")
    except OSError as error:
        yield f"cannot read: {error.strerror}"
        return
    if size != expected["bytes"]:
        yield f"{size} bytes, but the release manifest has {expected['bytes']}"
    if sha256 != expected["sha256"]:
        yield f"SHA-256 is {sha256}, but the release manifest has {expected['sha256']}"


def schema_difference(found, declared):
    """Describe how a schema differs from the declared one, or return None."""
    if found.equals(declared):
        return None
    extra, absent = (
        ", ".join(
            f"{field.name} ({field.type}{'' if field.nullable else ' not null'})"
            for field in one
            if field not in list(other)
        )
        for one, other in ((found, declared), (declared, found))
    )
    if not (extra or absent):
        return "schema has the declared columns repeated or in another order"
    return f"schema has {extra or 'no other column'} instead of {absent or 'nothing'}"


def pick(tables, name, columns):
    """Return these columns, or None when the table or the type of one is not usable."""
    if name not in tables:
        return None
    schema, declared = tables[name].schema, arrow_schema(name)
    for column in columns:
        if len(schema.get_all_field_indices(column)) != 1 or (
            schema.field(column).type != declared.field(column).type
        ):
            return None
    return tables[name].select(columns)


def sorted_values(rows, columns):
    """Return the values as text, sorted because group_by and join do not keep an order."""
    rows = rows.sort_by([(column, "ascending") for column in columns])
    for row in rows.select(columns).to_pylist():
        yield "/".join(str(value) for value in row.values())


def check_keys(tables):
    keys = {name: table.key for name, table in TABLES.items()}
    keys["alignment"] = [*REFERENCE, "camera_id"]
    for name, key in keys.items():
        rows = pick(tables, name, key)
        if rows is None:
            continue
        if name == "alignment":
            rows = rows.filter(pc.field("reference_frame_index").is_valid())
        rows = rows.group_by(key).aggregate([([], "count_all")])
        for value in sorted_values(rows.filter(pc.field("count_all") > 1), key):
            yield f"{name}.parquet: duplicate {'/'.join(key)} {value}"


def check_references(tables):
    for name, columns, target in REFERENCES:
        target_columns = FRAME[: len(columns)]
        rows, known = pick(tables, name, columns), pick(tables, target, target_columns)
        if rows is None or known is None:
            continue
        rows = rows.filter(pc.field(columns[-1]).is_valid()).group_by(columns).aggregate([])
        rows = rows.join(known, columns, target_columns, join_type="left anti")
        for value in sorted_values(rows, columns):
            yield f"{name}.parquet: {'/'.join(columns)} {value} is not in {target}.parquet"


def check_excluded(tables, excluded):
    rows = pick(tables, "recordings", SAMPLE)
    if rows is None:
        return
    samples = {tuple(row.values()) for row in rows.to_pylist()}
    for entry in excluded:
        sample = entry["take_id"], entry["camera_id"]
        if sample in samples:
            yield f"recordings.parquet: {'/'.join(sample)} is excluded in the release manifest"


def check_videos(tables):
    rows = pick(tables, "recordings", [*SAMPLE, "uri", "sha256"])
    if rows is None:
        return
    # A null here is already reported: the schema must have been changed to allow it
    for row in rows.drop_null().to_pylist():
        sample, uri = f"{row['take_id']}/{row['camera_id']}", row["uri"]
        if not in_data_root(uri):
            yield f"{sample}: URI must be relative and inside the data root: {uri}"
        elif not Path(uri).is_file():
            yield f"{sample}: video is missing: {uri}"
        else:
            try:
                sha256 = file_digest(uri, "sha256")
            except OSError as error:
                yield f"{sample}: cannot read {uri}: {error.strerror}"
                continue
            if sha256 != row["sha256"]:
                yield f"{sample}: SHA-256 of {uri} is {sha256}, not {row['sha256']}"


def find_content_problems(release, manifest):
    """Yield the problems found without the version or the videos; return the tables."""
    if manifest["schema_version"] != SCHEMA_VERSION:
        yield f"{MANIFEST}: schema_version is {manifest['schema_version']}, not {SCHEMA_VERSION}"

    for name, expected in manifest["files"].items():
        for problem in check_file(release / name, expected):
            yield f"{name}: {problem}"
    tables = {}
    for name in TABLES:
        path = release / f"{name}.parquet"
        if not path.is_file():
            continue
        try:
            # Not read_table: it adds a column for a parent directory named like a=b
            with pq.ParquetFile(path) as file:
                table = file.read()
            table.validate(full=True)
            difference = schema_difference(table.schema, arrow_schema(name))
        except (OSError, ValueError, pa.ArrowException) as error:
            yield f"{path.name}: cannot read the table: {error}"
            continue
        tables[name] = table
        rows = manifest["files"][path.name]["rows"]
        if len(table) != rows:
            yield f"{path.name}: {len(table)} rows, but the release manifest has {rows}"
        if difference:
            yield f"{path.name}: {difference}"
    yield from check_keys(tables)
    yield from check_references(tables)
    yield from check_excluded(tables, manifest.get("excluded", []))
    return tables


def find_problems(release, version, manifest):
    if manifest["dataset_version"] != version:
        yield f"{MANIFEST}: dataset_version is {manifest['dataset_version']}, not {version}"
    tables = yield from find_content_problems(release, manifest)
    yield from check_videos(tables)


def check(version, output_dir):
    release = output_dir / "releases" / version
    manifest = load_manifest(release / MANIFEST)
    count = 0
    for problem in find_problems(release, version, manifest):
        count += 1
        # One line each, whatever a name in the release or an error of PyArrow contains
        print(" ".join(problem.splitlines()))
    if count:
        print(f"{release}: {count} problems")
        sys.exit(1)
    print(f"{release}: intact")
