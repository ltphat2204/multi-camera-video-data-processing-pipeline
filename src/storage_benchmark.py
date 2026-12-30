import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

import psutil
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from src.schema import arrow_schema

REPEATS = 5
COPIES = 200
TWO_COLUMNS = ["timestamp_s", "sharpness"]
FILE_CACHE = (
    "Every file was read once before it was measured, so the times are for files "
    "in the operating system's cache, not for a cold disk"
)
SCHEMA = arrow_schema("frames")
BY_TAKE = ds.partitioning(pa.schema([SCHEMA.field("take_id")]), flavor="hive")
# Only an empty cell is null; by default "NA" or "nan" would be too
CSV = ds.CsvFileFormat(
    convert_options=pacsv.ConvertOptions(null_values=[""], strings_can_be_null=True)
)


def write_by_take(table, path):
    ds.write_dataset(
        table,
        path,
        format="parquet",
        partitioning=BY_TAKE,
        file_options=ds.ParquetFileFormat().make_write_options(compression="zstd"),
        max_partitions=len(table["take_id"].unique()),
    )


# How each format is written, and what tells PyArrow how to open it
FORMATS = {
    "csv": (pacsv.write_csv, {"format": CSV}),
    "parquet": (
        lambda table, path: pq.write_table(table, path, compression="zstd"),
        {"format": "parquet"},
    ),
    "parquet_by_take": (write_by_take, {"format": "parquet", "partitioning": BY_TAKE}),
}


def in_order(table):
    """Sort by every column: a partitioned dataset returns its takes in another order."""
    return table.sort_by([(name, "ascending") for name in table.column_names])


def replicate(table):
    """Return the table COPIES times, with takes of its own in every copy."""
    index = SCHEMA.get_field_index("take_id")
    copies = []
    for copy in range(COPIES):
        takes = pc.binary_join_element_wise(table["take_id"], f"copy{copy:03d}", "_")
        copies.append(table.set_column(index, SCHEMA.field(index), takes))
    return pa.concat_tables(copies)


def measure(table, directory):
    """Write the table in every format, check what each one returns, then time it."""
    take = table["take_id"][0]
    selected = pc.field("take_id") == take
    queries = {
        "read_all_s": {},
        "read_two_columns_s": {"columns": TWO_COLUMNS},
        "filter_take_s": {"filter": selected},
    }
    expected = {
        "read_all_s": in_order(table),
        "read_two_columns_s": in_order(table.select(TWO_COLUMNS)),
        "filter_take_s": in_order(table.filter(selected)),
    }

    def read(name, query):
        # Opening is part of the time: finding the files is a cost of partitioning
        dataset = ds.dataset(directory / name, schema=SCHEMA, **FORMATS[name][1])
        return dataset.to_table(**queries[query])

    for name, (write, _) in FORMATS.items():
        write(table, directory / name)
        for query, rows in expected.items():
            if not in_order(read(name, query)).equals(rows):
                sys.exit(f"{name} returned different data for {query}: nothing was measured")

    formats = {}
    for name in FORMATS:
        path = directory / name
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        formats[name] = {
            "files": len(files),
            "bytes": sum(file.stat().st_size for file in files),
        }
        for query in queries:
            times = []
            for _ in range(REPEATS):
                start = time.perf_counter()
                read(name, query)
                times.append(time.perf_counter() - start)
            formats[name][query] = statistics.median(times)
    return {
        "rows": len(table),
        "takes": len(table["take_id"].unique()),
        "filtered_rows": len(expected["filter_take_s"]),
        "formats": formats,
    }


def describe_machine():
    return {
        "platform": platform.platform(),
        "processor": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "memory_bytes": psutil.virtual_memory().total,
    }


def benchmark(version, output_dir):
    source = output_dir / "releases" / version / "frames.parquet"
    try:
        table = pq.read_table(source)
    except (OSError, pa.ArrowException) as error:
        sys.exit(f"Cannot read {source}: {error}")
    if not table.schema.equals(SCHEMA):
        sys.exit(f"{source} does not have the declared schema of the frames table")
    if not len(table):
        sys.exit(f"{source} has no rows to measure")

    scales = []
    try:
        for name, copies in (("real", 1), ("replicated", COPIES)):
            rows = table if copies == 1 else replicate(table)
            with tempfile.TemporaryDirectory(prefix=".tmp-", dir=output_dir) as directory:
                result = measure(rows, Path(directory))
            scales.append(
                {"name": name, "replicated": copies > 1, "copies": copies} | result
            )
            print(f"{name}: {result['rows']} rows, {result['takes']} takes")
            for format_name, measures in result["formats"].items():
                values = ", ".join(
                    f"{key} {value:.4f}" if key.endswith("_s") else f"{key} {value}"
                    for key, value in measures.items()
                )
                print(f"  {format_name}: {values}")
    except (OSError, pa.ArrowException) as error:
        sys.exit(f"Cannot benchmark {source}: {error}")

    report = {
        "dataset_version": version,
        "table": "frames",
        "environment": describe_machine()
        | {"python": platform.python_version(), "pyarrow": pa.__version__},
        "repeats": REPEATS,
        "file_cache": FILE_CACHE,
        "two_columns": TWO_COLUMNS,
        "scales": scales,
    }
    output = output_dir / "storage_benchmark.json"
    try:
        output.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError as error:
        sys.exit(f"Cannot write {output}: {error.strerror}")
    print(f"{output}: {len(scales)} scales, median of {REPEATS} runs")
