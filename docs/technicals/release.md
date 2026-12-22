# Bản phát hành

Đóng gói kết quả của [`frames build`](frames.md), [`temporal build`](temporal.md) và [`visual build`](visual.md) thành một bản phát hành có phiên bản. Chạy từ gốc repo, sau khi đã commit mã và cấu hình:

```
uv run python -m src.release build 1.0.0
```

Lệnh nhận `--inventory` và `--output-dir` như các lệnh trên, đọc kết quả trong thư mục đó và ghi vào `<output-dir>/releases/<phiên bản>/` (mặc định `outputs/releases/`). Mọi mẫu trong inventory đều có trong bản phát hành, kể cả mẫu lỗi, và lệnh vẫn trả exit 0.

## Cấu trúc

| File | Nội dung |
| --- | --- |
| `recordings.parquet` | Một dòng mỗi mẫu: `uri`, SHA-256 và thông số stream. Mẫu đúng checksum nhưng không đọc được có thông số stream là null |
| `frames.parquet` | Một dòng mỗi frame trong Manifest frame, kèm điểm hình ảnh và độ khác frame trước |
| `data_dictionary.md` | Kiểu, đơn vị, ý nghĩa của từng cột và của giá trị trống |
| `manifest.json` | Manifest phát hành |

Các bảng nén zstd, không chia partition. Dòng theo thứ tự inventory, rồi `frame_index`. Giá trị trống luôn là null, không phải 0 hay chuỗi rỗng.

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
| `configs`, `inputs` | SHA-256 của các cấu hình, inventory và từng file kết quả |
| `versions` | Phiên bản Python, thư viện, FFmpeg và FFprobe; `av_ffmpeg` là FFmpeg đi kèm PyAV |
| `files` | Dung lượng (`bytes`) và `sha256` của từng bảng và data dictionary; bảng có thêm số dòng (`rows`) |

## Phiên bản

Phiên bản do người phát triển đặt, dạng `MAJOR.MINOR.PATCH`:

- `MAJOR`: schema không còn tương thích với code đọc cũ.
- `MINOR`: thêm dữ liệu hoặc thêm cột.
- `PATCH`: sửa giá trị.

`schema_version` là một số riêng, chỉ tăng khi code đọc phải đổi. Phiên bản đã có thì không bao giờ bị ghi đè; muốn sửa thì phát hành phiên bản mới.

## Khi lệnh từ chối

Lệnh in lý do đầu tiên, trả exit 1 và không để lại thư mục phiên bản khi:

- Phiên bản sai dạng hoặc đã tồn tại.
- `src/` hoặc `configs/` có thay đổi chưa commit, kể cả file mới.
- `uri` là đường dẫn tuyệt đối hoặc có `..`; video thiếu hoặc sai SHA-256.
- Ngưỡng trong báo cáo QA khác `configs/temporal.yaml` hoặc `configs/visual.yaml`. Lệnh so giá trị, nên checkout lại file cấu hình không ảnh hưởng.
- File kết quả thiếu, sai cấu trúc, không khớp inventory hoặc Manifest frame. Bước nào ghi `decode_error` cho mẫu thì được có ít dòng hơn Manifest frame; các cột của bước đó là null ở những frame còn lại.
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
- `git_commit` và `versions` là của bước đóng gói, không chứng minh các bước trước cũng chạy bằng mã và công cụ đó.
- Hai lần đóng gói cùng đầu vào cho ra các bảng giống hệt từng byte chỉ khi cùng phiên bản PyArrow.
- Sao chép dữ liệu mà không giữ thời điểm sửa file có thể làm kết quả bị coi là cũ.

Bản phát hành chứa checksum và số đo từ dataset: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR. Xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).
