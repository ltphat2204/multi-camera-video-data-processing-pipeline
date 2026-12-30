# Bản phát hành

Đóng gói kết quả của [`frames build`](frames.md), [`temporal build`](temporal.md) và [`visual build`](visual.md) thành một bản phát hành có phiên bản. Chạy từ gốc repo, sau khi đã commit mã và cấu hình:

```
uv run python -m src.release build 1.0.0
```

Lệnh nhận `--inventory` và `--output-dir` như các lệnh trên, đọc kết quả trong thư mục đó và ghi vào `<output-dir>/releases/<phiên bản>/` (mặc định `outputs/releases/`). Mẫu không đọc được hoặc có Kết luận QA là `fail` vẫn nằm trong bản phát hành. Chỉ [mẫu bị loại](#mẫu-bị-loại) là không có. Lệnh vẫn trả exit 0 trong cả hai trường hợp.

`--subset-config` chọn cấu hình tập con được ghi vào Manifest phát hành, mặc định `configs/subset.yaml`; lệnh không đối chiếu nó với inventory. [`pipeline run`](pipeline.md) có đối chiếu, và gọi lệnh này với hai tùy chọn nữa: `--pipeline-config` ghi thêm hash của cấu hình pipeline (khi đó không có tập con mặc định), `--expected-commit` từ chối đóng gói nếu commit đã khác.

## Cấu trúc

| File | Nội dung |
| --- | --- |
| `recordings.parquet` | Một dòng mỗi mẫu: `uri`, SHA-256, Kết luận QA (`qa_status`, `qa_detail`) và thông số stream. Mẫu đúng checksum nhưng không đọc được có thông số stream là null |
| `frames.parquet` | Một dòng mỗi frame trong Manifest frame, kèm điểm hình ảnh và độ khác frame trước |
| `qa_events.parquet` | Một dòng mỗi phát hiện ở một camera, từ giải mã, thời gian và hình ảnh |
| `alignment.parquet` | Mọi dòng của [bảng ghép camera](temporal.md), gồm cả frame không có đối ứng |
| `data_dictionary.md` | Kiểu, đơn vị, ý nghĩa của từng cột và của giá trị trống |
| `manifest.json` | Manifest phát hành |

Các bảng nén zstd, không chia partition. Dòng của `recordings` và `frames` theo thứ tự inventory, rồi `frame_index`; `qa_events` theo `event_id`; `alignment` giữ thứ tự của `alignment.csv`. Giá trị trống luôn là null, không phải 0 hay chuỗi rỗng.

`uri` là đường dẫn tương đối tính từ thư mục gốc của dữ liệu, tức thư mục chạy lệnh. Video không được sao chép vào bản phát hành.

Schema được khai báo một lần trong [`src/schema.py`](../../src/schema.py); data dictionary được sinh từ đó.

`manifest.json` gồm:

| Trường | Ý nghĩa |
| --- | --- |
| `dataset_version`, `schema_version` | Phiên bản dữ liệu và phiên bản schema |
| `created_at` | Thời điểm tạo, theo UTC |
| `git_commit` | Commit của mã dùng để đóng gói |
| `source` | Tên và phiên bản của nguồn |
| `timestamp_convention` | `timestamp_s` là thời điểm trình chiếu tính bằng giây, không phải thời điểm ghi |
| `configs` | SHA-256 của cấu hình tập con đã dùng, `configs/temporal.yaml` và `configs/visual.yaml`; bản phát hành do pipeline tạo có thêm cấu hình pipeline, và không có cấu hình tập con nếu pipeline không khai báo |
| `inputs` | SHA-256 của inventory và từng file kết quả |
| `versions` | Phiên bản Python, thư viện, FFmpeg và FFprobe; `av_ffmpeg` là FFmpeg đi kèm PyAV |
| `excluded` | Các [mẫu bị loại](#mẫu-bị-loại); danh sách rỗng khi không có. Bản phát hành cũ có thể không có trường này |
| `files` | Dung lượng (`bytes`) và `sha256` của từng bảng và data dictionary; bảng có thêm số dòng (`rows`) |

## Mẫu bị loại

Mẫu có file bị mất hoặc sai checksum lúc giải mã không có dòng nào trong cả bốn bảng, gồm cả phát hiện và dòng ghép của nó. Lệnh in từng mẫu bị loại và ghi vào `excluded` của Manifest phát hành: `take_id`, `camera_id` và `reason`.

| `reason` | Ý nghĩa |
| --- | --- |
| `missing_file` | Không có file ở `uri` |
| `checksum_mismatch` | SHA-256 của file khác inventory |

Các camera còn lại của take giữ nguyên Kết luận QA: phát hiện của mẫu bị loại không tính cho chúng. Nếu take còn dưới hai camera có thời điểm trình chiếu thì [không có kết luận](#kết-luận-qa), trừ khi đã `fail`. Take không còn camera nào thì không có trong các bảng.

Báo cáo của các bước QA vẫn gồm toàn bộ inventory, nên vẫn ghi mẫu bị loại là camera thiếu.

## Kết luận QA

`qa_status` lấy kết quả xấu nhất của giải mã, thời gian và hình ảnh. `verdict` trong báo cáo của [QA hình ảnh](visual.md) chỉ xét hình ảnh, nên có thể khác.

| `qa_status` | Điều kiện |
| --- | --- |
| `fail` | Có lỗi giải mã trong `frames_report.json`, hoặc phát hiện mức `error` |
| null | Không có lỗi chắc chắn, nhưng có bước không chấm được trọn vẹn |
| `review` | Mọi bước chấm trọn vẹn, chỉ có nghi vấn |
| `pass` | Mọi bước chấm trọn vẹn và không có phát hiện |

`qa_detail` nêu từng bước không chấm được trọn vẹn và lý do, kể cả khi camera đã `fail`; null khi không có bước nào như vậy. Các trường hợp:

- Take có ít hơn hai camera có thời điểm trình chiếu, nên không so được thời gian.
- Bước tìm đứng hình hoặc bước chấm hình ảnh không giải mã được trọn vẹn video.
- Video không có texture, nên không chấm được mờ và che khuất.

Take có đúng hai camera vẫn được coi là chấm trọn vẹn; phát hiện khi đó thuộc về cả cặp. Lỗi khi vẽ contact sheet và việc thiếu thời điểm ghi không ảnh hưởng kết luận.

Trong `qa_events`, phát hiện của một cặp camera có hai dòng chung `event_id` và được tính cho cả hai camera. Muốn đếm phát hiện thì đếm số `event_id` khác nhau. `event_id` giống nhau giữa các lần đóng gói cùng đầu vào, nhưng có thể đổi khi đầu vào đổi. Ý nghĩa của từng `type` và đơn vị của `value` nằm trong data dictionary; cách phát hiện ở [QA thời gian](temporal.md) và [QA hình ảnh](visual.md).

## Truy vấn

Chỉ cần PyArrow. Ví dụ dùng take `take_a` và camera `cam01`:

```python
import pyarrow.compute as pc
import pyarrow.parquet as pq

release = "outputs/releases/1.0.0"
one_take = [("take_id", "=", "take_a")]
one_camera = [*one_take, ("camera_id", "=", "cam01")]

# Các mẫu của một take
take = pq.read_table(f"{release}/recordings.parquet", filters=one_take)

# Các frame của một camera, chỉ đọc những cột cần dùng
columns = ["frame_index", "timestamp_s", "sharpness"]
frames = pq.read_table(f"{release}/frames.parquet", columns=columns, filters=one_camera)

# Mẫu theo Kết luận QA; muốn chặt hơn thì chỉ lấy "pass"
usable = [("qa_status", "in", ["pass", "review"])]
usable = pq.read_table(f"{release}/recordings.parquet", filters=usable)

# Mẫu không có kết luận: phép so sánh với null không khớp dòng nào, nên phải dùng is_null
unjudged = pc.field("qa_status").is_null()
unjudged = pq.read_table(f"{release}/recordings.parquet", filters=unjudged)
print(unjudged.select(["take_id", "camera_id", "qa_detail"]).to_pylist())

# Các frame của những mẫu dùng được; phép join không giữ thứ tự dòng
key = ["take_id", "camera_id"]
usable_frames = pq.read_table(f"{release}/frames.parquet")
usable_frames = usable_frames.join(usable.select(key), key, join_type="inner")

# Phát hiện ở một camera, gồm cả phát hiện của cặp
events = pq.read_table(f"{release}/qa_events.parquet", filters=one_camera)

# Số phát hiện, mỗi phát hiện của cặp chỉ đếm một lần
event_ids = pq.read_table(f"{release}/qa_events.parquet", columns=["event_id"])
event_count = pc.count_distinct(event_ids["event_id"]).as_py()

# Các frame có đối ứng giữa camera tham chiếu và camera còn lại
matched = [*one_take, ("status", "=", "matched")]
pairs = pq.read_table(f"{release}/alignment.parquet", filters=matched)
```

## Kiểm tra

Chạy từ thư mục gốc của dữ liệu, vì `uri` tính từ đó:

```
uv run python -m src.release check 1.0.0
```

Lệnh nhận `--output-dir`, chỉ đọc bản phát hành và video, không cần inventory hay Git. Các kiểm tra:

| Đối tượng | Kiểm tra |
| --- | --- |
| Manifest phát hành | `dataset_version` đúng phiên bản được kiểm tra; `schema_version` đúng phiên bản của code; mẫu trong `excluded`, nếu có, không nằm trong `recordings` |
| File | Đủ bốn bảng và data dictionary; dung lượng và SHA-256 đúng Manifest phát hành |
| Bảng | Đọc được; số dòng đúng Manifest phát hành; tên, kiểu, thứ tự cột và cột nào được trống đúng khai báo |
| Khóa | Không trùng. `alignment` có tối đa một dòng cho mỗi frame tham chiếu và camera |
| Tham chiếu | Mọi `take_id`, `camera_id` có trong `recordings`; frame ở cả hai phía của `alignment` có trong `frames`. Ô trống không tham chiếu gì |
| Video | `uri` là đường dẫn tương đối, không có `..`; file tồn tại và đúng SHA-256 trong `recordings` |

Lệnh in mọi sai lệch, mỗi sai lệch một dòng, rồi dòng cuối ghi tổng số và trả exit 1; bản phát hành nguyên vẹn thì trả exit 0. Khóa trùng được in một lần cho mỗi giá trị khóa, tham chiếu sai một lần cho mỗi mẫu hoặc frame không tồn tại.

Manifest phát hành thiếu hoặc sai cấu trúc thì lệnh dừng ngay với exit 1. Bảng không đọc được, hoặc cột bị thiếu hay sai kiểu, làm các kiểm tra khóa, tham chiếu và video cần đến nó bị bỏ qua; sửa xong thì chạy lại.

SHA-256 của các bảng nằm ngay trong Manifest phát hành, nên lệnh phát hiện file hỏng hoặc bị sửa nhầm, không phát hiện được người cố ý sửa cả bảng lẫn Manifest phát hành.

## Phiên bản

Phiên bản do người phát triển đặt, dạng `MAJOR.MINOR.PATCH`:

- `MAJOR`: schema không còn tương thích với code đọc cũ.
- `MINOR`: thêm dữ liệu hoặc thêm cột.
- `PATCH`: sửa giá trị.

`schema_version` là một số riêng, chỉ tăng khi code đọc phải đổi. Phiên bản đã có thì không bao giờ bị ghi đè; muốn sửa thì phát hành phiên bản mới.

## Khi `build` từ chối

Lệnh in lý do đầu tiên, trả exit 1 và không để lại thư mục phiên bản khi:

- Phiên bản sai dạng hoặc đã tồn tại.
- `src/` hoặc `configs/` có thay đổi chưa commit, kể cả file mới; hoặc cấu hình được chỉ định không được Git theo dõi.
- Commit khác `--expected-commit`, nếu có tùy chọn này.
- `uri` là đường dẫn tuyệt đối hoặc có `..`, hoặc có video không mở được để tính SHA-256.
- Mọi mẫu đều bị loại.
- Tình trạng file khác lúc giải mã: file bị mất hoặc bị đổi sau `frames build`, hoặc đã được khôi phục.
- Ngưỡng trong báo cáo QA khác `configs/temporal.yaml` hoặc `configs/visual.yaml`. Lệnh so giá trị, nên checkout lại file cấu hình không ảnh hưởng.
- File kết quả thiếu, sai cấu trúc, không khớp inventory hoặc Manifest frame, kể cả bảng ghép và phát hiện nhắc đến take, camera hoặc frame không có thật. `verdict` trong báo cáo hình ảnh phải khớp với phát hiện và lỗi của camera. Bước nào ghi `decode_error` cho mẫu thì được có ít dòng hơn Manifest frame; các cột của bước đó là null ở những frame còn lại.
- File kết quả cũ hơn đầu vào của nó, theo thời điểm sửa file:

| Bước | Đầu vào |
| --- | --- |
| `frames build` | Inventory, video |
| `temporal build` | Inventory, video, `frames.csv`; `takes.json` và `timesync.csv` của nguồn nếu có |
| `visual build` | Inventory, video, `frames.csv`, `frames_report.json` |

Gặp kết quả cũ hoặc không khớp thì chạy lại bước đó và các bước sau nó.

Các file được ghi vào thư mục tạm rồi mới đổi tên thành thư mục phiên bản. Nếu tiến trình bị tắt đột ngột, có thể còn thư mục `.tmp-*` trong `releases/`; xóa được.

## Giới hạn

- Bản phát hành không tự đủ: cần thư mục gốc chứa video để dùng `uri`.
- `git_commit` và `versions` là của bước đóng gói, không chứng minh các bước trước cũng chạy bằng mã và công cụ đó. Với bản phát hành do [pipeline](pipeline.md) tạo, commit được kiểm tra trước khi giải mã và lúc đóng gói.
- Hai lần đóng gói cùng đầu vào cho ra các bảng giống hệt từng byte chỉ khi cùng phiên bản PyArrow.
- Sao chép dữ liệu mà không giữ thời điểm sửa file có thể làm kết quả bị coi là cũ.

Bản phát hành chứa checksum và số đo từ dataset: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR. Xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).
