from collections import namedtuple

import pyarrow as pa

# Raised when code that reads a release must change
SCHEMA_VERSION = 1

# row: what one row is; key: the columns that identify it
Table = namedtuple("Table", "row key columns")
# null: what an empty value means, or None for a column that is never empty
Column = namedtuple("Column", "name type unit description null")

TAKE = Column("take_id", pa.string(), None, "Take, theo tên của nguồn", None)
CAMERA = Column("camera_id", pa.string(), None, "Camera trong take", None)

UNREADABLE = "Không đọc được video"
UNDECLARED = "Không đọc được video, hoặc video không khai báo"
NO_PTS = "Frame thiếu PTS"
UNSCORED = "Bước chấm hình ảnh không đọc được frame này"
NO_TEXTURE = f"{UNSCORED}, hoặc video không có texture"

# Every field of a sample in streams.json besides its take and camera
STREAM = [
    Column("stream_id", pa.int64(), None, "Số thứ tự của stream video trong file", UNREADABLE),
    Column("container", pa.string(), None, "Định dạng file", UNREADABLE),
    Column("codec", pa.string(), None, "Codec của stream", UNDECLARED),
    Column("profile", pa.string(), None, "Profile của codec", UNDECLARED),
    Column("pixel_format", pa.string(), None, "Định dạng pixel", UNDECLARED),
    Column("width", pa.int64(), "pixel", "Chiều rộng", UNREADABLE),
    Column("height", pa.int64(), "pixel", "Chiều cao", UNREADABLE),
    Column("avg_frame_rate", pa.string(), "frame/giây", "Tốc độ frame trung bình, dạng phân số", UNREADABLE),
    Column("r_frame_rate", pa.string(), "frame/giây", "Tốc độ frame cơ sở, dạng phân số", UNREADABLE),
    Column("time_base", pa.string(), "giây", "Đơn vị của PTS, dạng phân số", UNREADABLE),
    Column("start_pts", pa.int64(), "time_base", "PTS đầu tiên mà stream khai báo", UNDECLARED),
    Column("duration_s", pa.float64(), "giây", "Thời lượng khai báo", UNDECLARED),
    Column("declared_frames", pa.int64(), "frame", "Số frame khai báo, có thể khác số frame giải mã được", UNDECLARED),
    Column("has_b_frames", pa.bool_(), None, "Stream có B-frame", UNREADABLE),
]  # fmt: skip

TABLES = {
    "recordings": Table(
        "một mẫu trong inventory",
        ["take_id", "camera_id"],
        [
            TAKE,
            CAMERA,
            Column("uri", pa.string(), None, "Video, tính từ thư mục gốc của dữ liệu", None),
            Column("sha256", pa.string(), None, "SHA-256 của video", None),
            *STREAM,
        ],
    ),
    "frames": Table(
        "một frame trong Manifest frame",
        ["take_id", "camera_id", "frame_index"],
        [
            TAKE,
            CAMERA,
            Column("frame_index", pa.int64(), None, "Số thứ tự của frame trong mẫu, từ 0", None),
            Column("pts", pa.int64(), "time_base", "PTS của frame", NO_PTS),
            Column("time_base", pa.string(), "giây", "Đơn vị của PTS, dạng phân số", None),
            Column("timestamp_s", pa.float64(), "giây", "Thời điểm trình chiếu, không phải thời điểm ghi", NO_PTS),
            Column("brightness", pa.float64(), "mức xám 0–255", "Độ sáng trung bình", UNSCORED),
            Column("black_ratio", pa.float64(), "tỷ lệ 0–1", "Tỷ lệ pixel đen", UNSCORED),
            Column("clipped_ratio", pa.float64(), "tỷ lệ 0–1", "Tỷ lệ pixel cháy", UNSCORED),
            Column("sharpness", pa.float64(), "lần mức thường", "Điểm nét so với mức thường của camera", NO_TEXTURE),
            Column("occlusion", pa.float64(), "tỷ lệ 0–1", "Tỷ lệ ô được dùng đã mất texture", NO_TEXTURE),
            Column("mean_abs_diff", pa.float64(), "mức xám 0–255", "Chênh lệch trung bình với frame liền trước", "Frame đầu của mẫu, hoặc bước tìm đứng hình không đọc được frame này"),
        ],
    ),
}  # fmt: skip


def arrow_schema(table):
    return pa.schema(
        pa.field(column.name, column.type, nullable=column.null is not None)
        for column in TABLES[table].columns
    )


def data_dictionary():
    """Describe every column of every table as Markdown."""
    lines = [
        "# Data dictionary",
        "",
        f"Schema version: {SCHEMA_VERSION}. Mỗi bảng là một file `<bảng>.parquet`.",
        "Giá trị trống luôn là null.",
    ]
    for name, table in TABLES.items():
        key = ", ".join(f"`{column}`" for column in table.key)
        lines += ["", f"## `{name}`", "", f"Mỗi dòng là {table.row}. Khóa: {key}.", ""]
        lines += ["| Cột | Kiểu | Đơn vị | Ý nghĩa | Khi trống |", "| --- | --- | --- | --- | --- |"]
        lines += [
            f"| `{column.name}` | {column.type} | {column.unit or '—'} "
            f"| {column.description} | {column.null or 'Không bao giờ trống'} |"
            for column in table.columns
        ]
    return "\n".join(lines) + "\n"
