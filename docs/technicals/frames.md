# Giải mã và Manifest frame

Giải mã toàn bộ mẫu trong inventory, ghi Manifest frame (`outputs/frames.csv`), stream metadata (`outputs/streams.json`) và báo cáo lỗi (`outputs/frames_report.json`):

```
uv run python -m src.frames build
```

Dùng `--inventory` để chọn inventory khác và `--output-dir` để chọn thư mục ghi kết quả. `timestamp_s` là thời điểm trình chiếu, không phải thời điểm ghi của camera.

Gặp mẫu lỗi, lệnh giữ các frame đã đọc, xử lý tiếp các mẫu còn lại, ghi đủ kết quả rồi trả exit 1. Báo cáo gồm số mẫu đạt (`passed`), số mẫu lỗi (`failed`) và danh sách `errors`; mỗi mẫu lỗi có `reason`, `detail` và số frame đã đọc (`decoded_frames`). `reason` là nguyên nhân đầu tiên theo thứ tự:

| `reason` | Ý nghĩa |
| --- | --- |
| `missing_file` | Không tìm thấy file |
| `checksum_mismatch` | SHA-256 khác inventory |
| `unreadable` | Không đọc được thông số hoặc frame đầu |
| `decode_error` | Decoder báo lỗi giữa chừng, hoặc trả về frame hỏng |
| `frame_count_mismatch` | Số frame giải mã được khác số frame container khai báo; bỏ qua nếu container không khai báo |
| `missing_pts` | Có frame thiếu PTS; frame đó vẫn có dòng, với `pts` và `timestamp_s` để trống |

Mẫu lỗi ở ba nguyên nhân đầu không được giải mã nên không có trong Manifest frame và stream metadata. File bị cắt cụt mà container không khai báo số frame (như MKV) vẫn có thể được tính là đạt.

Mỗi mẫu đọc được ít nhất một frame có một contact sheet `outputs/contact_sheets/<take>_<camera>.jpg`: mỗi giây một frame theo thời điểm trình chiếu, tính từ frame đầu. Mỗi ô ghi `frame_index` và `timestamp_s` (làm tròn 3 chữ số) để tra về Manifest frame; frame thiếu PTS chỉ được lấy nếu là frame đầu, ghi "no PTS". Mẫu không còn đọc được frame nào thì ảnh cũ của nó bị xóa. Nếu hai mẫu có contact sheet trùng tên (không phân biệt hoa thường), lệnh dừng trước khi giải mã với exit 1.

Contact sheet chứa hình ảnh từ dataset. Chỉ giữ contact sheet trên máy: không commit, không đính kèm vào issue hay PR. Lab22 chỉ cho phép đưa vài frame tĩnh vào README hoặc demo; xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).

Đối chiếu kết quả của `build` với FFprobe trước khi dùng:

```
uv run python -m src.frames check
```

Lệnh nhận `--inventory` và `--output-dir` như `build`, và không ghi file nào. Với mẫu không lỗi, PTS theo thứ tự trình chiếu, số frame, `timestamp_s` và stream metadata phải khớp hoàn toàn. Mẫu đã có trong báo cáo lỗi không được so, vì FFprobe có thể đọc tiếp qua chỗ hỏng. Mẫu trong inventory mà không có trong Manifest frame lẫn báo cáo, hoặc ngược lại, là sai lệch. Mỗi sai lệch được in một dòng kèm tên mẫu, và lệnh trả exit 1; thiếu file kết quả hoặc file sai cấu trúc thì lệnh dừng ngay với exit 1. Lệnh không kiểm tra lại checksum của video.

So sánh PyAV (tắt và bật đa luồng) với OpenCV trên camera đầu tiên của mỗi take, ghi `outputs/benchmark.json`:

```
uv run python -m src.frames benchmark
```

Lệnh nhận `--inventory` và `--output-dir` như `build`, và chỉ chạy trên Windows. Mỗi chế độ đọc hết video và xuất BGR, chạy 3 lần trong tiến trình riêng. `decode_s` (gồm cả mở file) và `peak_rss_bytes` (gồm cả thư viện đã nạp) là trung vị. OpenCV chạy với số luồng mặc định; nó bỏ độ lệch đầu stream và trả 0 khi thiếu PTS, nên thời điểm trình chiếu của nó có thể khác PyAV.
