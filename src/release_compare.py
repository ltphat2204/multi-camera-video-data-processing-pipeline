import sys

import pyarrow.parquet as pq

from src.release_check import (
    EXCLUDED_FIELDS,
    MANIFEST,
    MANIFEST_FIELDS,
    SAMPLE,
    find_content_problems,
    load_manifest,
)
from src.schema import TABLES

EVENT = ["event_id", *SAMPLE, "stage", "type"]
# What the results came from; files holds the results, and created_at always differs
ORIGIN = [name for name in MANIFEST_FIELDS if name not in ("created_at", "files")]


def load_release(release):
    """Return the manifest of a release, or exit when its tables cannot be trusted."""
    manifest = load_manifest(release / MANIFEST)
    problems = [" ".join(line.splitlines()) for line in find_content_problems(release, manifest)]
    if problems:
        sys.exit("\n".join([f"{release} is not a valid release:", *problems]))
    return manifest


def read_rows(path, columns):
    # Not read_table: it adds a column for a parent directory named like a=b
    with pq.ParquetFile(path) as file:
        return file.read(columns).to_pylist()


def only_in_one(a, b, columns):
    """Yield the rows, by these columns, that only one of the releases has."""
    a, b = ({tuple(row[column] for column in columns) for row in rows} for rows in (a, b))
    for row in sorted(a ^ b):
        yield f"{'/'.join(str(value) for value in row)} only in {'A' if row in a else 'B'}"


def result_differences(releases, manifests):
    for name, columns, label in (("recordings", SAMPLE, ""), ("qa_events", EVENT, "event_id ")):
        rows = [read_rows(release / f"{name}.parquet", columns) for release in releases]
        for difference in only_in_one(*rows, columns):
            yield f"{name}.parquet: {label}{difference}"
    # Releases made before samples could be excluded do not have this field
    excluded = [manifest.get("excluded", []) for manifest in manifests]
    for difference in only_in_one(*excluded, list(EXCLUDED_FIELDS)):
        yield f"excluded: {difference}"
    for name in TABLES:
        a, b = (manifest["files"][f"{name}.parquet"] for manifest in manifests)
        if a["sha256"] != b["sha256"]:
            yield (
                f"{name}.parquet: SHA-256 is {a['sha256']} in A, {b['sha256']} in B "
                f"({a['rows']} and {b['rows']} rows)"
            )


def origin_differences(manifests):
    for name in ORIGIN:
        a, b = (manifest[name] for manifest in manifests)
        if not isinstance(a, dict):
            a, b = {"": a}, {"": b}
        for key in [*a, *(key for key in b if key not in a)]:
            if a.get(key) != b.get(key):
                label = f"{name} {key}".rstrip()
                yield f"{label}: {a.get(key, 'nothing')} in A, {b.get(key, 'nothing')} in B"


def compare(*releases):
    manifests = [load_release(release) for release in releases]
    print(f"A: {releases[0]}\nB: {releases[1]}")
    differences = list(result_differences(releases, manifests))
    for line in [*differences, *origin_differences(manifests)]:
        print(" ".join(line.splitlines()))
    if differences:
        print(f"Other results: {len(differences)} differences")
        sys.exit(1)
    print("The same results")
