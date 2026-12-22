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

UNMATCHED = "Frame không có đối ứng"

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

NO_INTERVAL = "Phát hiện của cả video, không có khoảng thời gian"
EVENT_TYPES = (
    "Loại phát hiện. `decode`: `unreadable` (không đọc được video), `decode_error` (giải mã lỗi "
    "hoặc có frame hỏng), `frame_count_mismatch` (số frame khác khai báo), `missing_pts` (có frame "
    "thiếu PTS). `temporal`: `missing_camera` (không có frame nào dùng được), `frame_gap` (mất "
    "frame ở giữa), `duplicate_pts` (hai frame cùng PTS), `offset` (lệch không đổi), `drift` (lệch "
    "tăng hoặc giảm dần), `missing_coverage` (bắt đầu muộn hoặc kết thúc sớm), `freeze` (đứng "
    "hình). `visual`: `underexposed` (quá tối), `overexposed` (quá sáng), `blur` (mờ), "
    "`occlusion` (che khuất)"
)
EVENT_VALUES = (
    "`frame_gap`: số frame mất; `freeze`: số frame lặp; `offset`: mili giây, dương là camera muộn; "
    "`drift`: phần triệu, dương là nhịp frame chậm hơn; `underexposed`, `overexposed`: độ sáng "
    "tệ nhất, mức xám 0–255; `blur`: điểm nét thấp nhất, lần mức thường; `occlusion`: tỷ lệ ô bị "
    "che cao nhất, 0–1. Với một cặp camera, giá trị là của camera ở dòng sau so với dòng trước"
)

TABLES = {
    "recordings": Table(
        "một mẫu trong inventory",
        ["take_id", "camera_id"],
        [
            TAKE,
            CAMERA,
            Column("uri", pa.string(), None, "Video, tính từ thư mục gốc của dữ liệu", None),
            Column("sha256", pa.string(), None, "SHA-256 của video", None),
            Column("qa_status", pa.string(), None, "Kết luận QA chung từ giải mã, thời gian và hình ảnh: `fail` (có lỗi chắc chắn), `review` (chỉ có nghi vấn), `pass` (không có phát hiện)", "Có bước không chấm được trọn vẹn và không có lỗi chắc chắn; lý do ở `qa_detail`"),
            Column("qa_detail", pa.string(), None, "Những bước không chấm được trọn vẹn và lý do; các phát hiện nằm ở bảng `qa_events`", "Mọi bước đã chấm trọn vẹn"),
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
    "qa_events": Table(
        "một phát hiện ở một camera; phát hiện của một cặp camera có hai dòng chung `event_id`",
        ["event_id", "camera_id"],
        [
            Column("event_id", pa.int64(), None, "Số thứ tự của phát hiện trong bản phát hành, từ 1; đếm phát hiện theo giá trị khác nhau của cột này", None),
            TAKE,
            CAMERA,
            Column("stage", pa.string(), None, "Bước ghi nhận: `decode` (giải mã), `temporal` (thời gian), `visual` (hình ảnh)", None),
            Column("type", pa.string(), None, EVENT_TYPES, None),
            Column("severity", pa.string(), None, "`error` (lỗi chắc chắn) hoặc `suspicion` (nghi vấn, cần người xem lại)", None),
            Column("start_s", pa.float64(), "giây", "Đầu khoảng, theo thời điểm trình chiếu", NO_INTERVAL),
            Column("end_s", pa.float64(), "giây", "Cuối khoảng: thời điểm frame hết lỗi (không thuộc khoảng); với `offset`, `drift`, `missing_camera` là frame cuối; bằng `start_s` với `duplicate_pts`", NO_INTERVAL),
            Column("value", pa.float64(), "tùy `type`", EVENT_VALUES, "Loại phát hiện không có giá trị"),
            Column("at", pa.string(), None, "Đầu bị thiếu của `missing_coverage`: `start` hoặc `end`", "Loại phát hiện khác"),
        ],
    ),
    "alignment": Table(
        "một cặp frame của camera tham chiếu và một camera khác trong take, hoặc một frame không có đối ứng; mỗi frame tham chiếu và camera có tối đa một dòng",
        [],
        [
            TAKE,
            Column("reference_camera_id", pa.string(), None, "Camera tham chiếu", "Take không có camera nào có thời điểm trình chiếu"),
            Column("reference_frame_index", pa.int64(), None, "Frame của camera tham chiếu, như `frames.frame_index`", UNMATCHED + " của camera còn lại"),
            Column("reference_timestamp_s", pa.float64(), "giây", "Thời điểm trình chiếu của frame tham chiếu", f"Không có frame tham chiếu, hoặc {NO_PTS.lower()}"),
            Column("camera_id", pa.string(), None, "Camera còn lại", None),
            Column("frame_index", pa.int64(), None, "Frame của camera còn lại, như `frames.frame_index`", UNMATCHED + " của camera tham chiếu"),
            Column("timestamp_s", pa.float64(), "giây", "Thời điểm trình chiếu của frame ở camera còn lại", f"Không có frame ở camera còn lại, hoặc {NO_PTS.lower()}"),
            Column("delta_s", pa.float64(), "giây", "`timestamp_s` trừ `reference_timestamp_s`", UNMATCHED),
            Column("capture_delta_s", pa.float64(), "giây", "Chênh lệch thời điểm ghi giữa hai frame theo ước lượng của nguồn; dương là camera còn lại ghi muộn hơn", f"{UNMATCHED}, hoặc nguồn không có đủ dữ liệu thời điểm ghi"),
            Column("status", pa.string(), None, "`matched` (có đối ứng) hoặc `unmatched`", None),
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
        key = ", ".join(f"`{column}`" for column in table.key) or "không có"
        lines += ["", f"## `{name}`", "", f"Mỗi dòng là {table.row}. Khóa: {key}.", ""]
        lines += ["| Cột | Kiểu | Đơn vị | Ý nghĩa | Khi trống |", "| --- | --- | --- | --- | --- |"]
        lines += [
            f"| `{column.name}` | {column.type} | {column.unit or '—'} "
            f"| {column.description} | {column.null or 'Không bao giờ trống'} |"
            for column in table.columns
        ]
    return "\n".join(lines) + "\n"
