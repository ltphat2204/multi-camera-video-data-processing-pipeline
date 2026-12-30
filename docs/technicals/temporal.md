# QA thời gian

Ghép frame giữa các camera của từng take theo thời điểm trình chiếu, ghi bảng ghép (`outputs/alignment.csv`) và báo cáo QA thời gian (`outputs/temporal_report.json`):

```
uv run python -m src.temporal build
```

Lệnh nhận `--inventory` và `--output-dir` như `frames build`, và đọc Manifest frame `frames.csv` trong thư mục đó, nên chạy `frames build` trước. Camera trong Manifest frame mà không có trong inventory bị bỏ qua.

- Thời điểm trình chiếu là `pts × time_base` tính bằng giây, không trừ thời điểm frame đầu.
- Camera tham chiếu là camera đầu tiên theo thứ tự inventory có ít nhất một frame có PTS.
- Ghép gần nhất, một-một giữa camera tham chiếu và từng camera còn lại. Tolerance là nửa chu kỳ frame của camera tham chiếu, chu kỳ là trung vị các bước thời điểm trình chiếu lớn hơn 0.

`alignment.csv` có một dòng cho mỗi cặp (frame tham chiếu, camera còn lại), cộng một dòng cho mỗi frame không có đối ứng của camera còn lại:

| Cột | Ý nghĩa |
| --- | --- |
| `take_id` | Take |
| `reference_camera_id` | Camera tham chiếu; trống nếu take không có camera nào dùng được |
| `reference_frame_index`, `reference_timestamp_s` | Frame phía tham chiếu; trống ở dòng riêng của frame không có đối ứng |
| `camera_id` | Camera còn lại |
| `frame_index`, `timestamp_s` | Frame phía camera còn lại; trống nếu frame tham chiếu không có đối ứng |
| `delta_s` | `timestamp_s - reference_timestamp_s` của cặp đã ghép |
| `capture_delta_s` | Thời điểm ghi của frame phía camera còn lại trừ frame phía tham chiếu, tính bằng giây, theo timesync; trống nếu không tính được |
| `status` | `matched` hoặc `unmatched` |

Frame thiếu PTS không được ghép nhưng vẫn có dòng `unmatched`, với `reference_timestamp_s` hoặc `timestamp_s` để trống.

`temporal_report.json` có `thresholds` (ngưỡng đứng hình đã dùng, `freeze_threshold`) và `takes`, mỗi take gồm `take_id`, `reference_camera_id`, `tolerance_s`, `timing_limit` (xem bên dưới) và:

- `cameras`: `frames` (số frame), `matched_frames` và `matched_ratio` (số và tỷ lệ frame có đối ứng; với camera tham chiếu là frame ghép được với ít nhất một camera), `coverage` (`start_s`, `end_s` của frame có PTS), `delta_s` (`first`, `last`, `median`, `max_abs` theo thứ tự thời gian; `null` với camera tham chiếu hoặc khi không ghép được frame nào), `capture_delta_s` (cùng dạng, tính trên `capture_delta_s` của các cặp đã ghép) và `capture_limit` (lý do cột này trống ở một phần hoặc toàn bộ; `null` nếu không có giới hạn).
- `findings`: mỗi phát hiện có `camera_id`, `type`, `severity`, khoảng `start_s`–`end_s` và `value` (giá trị ước lượng, `null` nếu không có). Các `type` mức `error` (`freeze`, mức `suspicion`, được mô tả bên dưới):
  - `missing_camera`: camera trong inventory không có frame nào có PTS; khoảng là coverage của camera tham chiếu, `null` nếu take không có camera tham chiếu.
  - `frame_gap`: mất frame ở giữa. Khoảng `[start_s, end_s)` từ thời điểm của frame mất đầu tiên (PTS frame trước cộng một chu kỳ, thêm một chu kỳ cho mỗi frame thiếu PTS nằm giữa) đến PTS của frame còn lại kế tiếp; `value` là số frame mất ước lượng, bằng bước thời điểm trình chiếu chia chu kỳ frame (làm tròn) trừ 1, nên làm tròn PTS không bị tính. Chu kỳ là trung vị bước thời điểm trình chiếu của chính camera đó. Frame thiếu PTS nằm trong khoảng không bị tính là mất.
  - `duplicate_pts`: hai frame liền nhau có cùng PTS; `start_s` bằng `end_s`. Nếu thời điểm lặp để lại chỗ trống thì có thêm `frame_gap`.
  - `offset`, `drift`, `missing_coverage`: lệch thời gian của cả camera, được mô tả ngay dưới đây.

Với mỗi camera có frame có PTS, lệnh so thời điểm frame đầu, frame cuối và nhịp frame (trung bình các bước bình thường, không tính frame gap, `duplicate_pts` và bước qua frame thiếu PTS) với trung vị các camera trong take, kể cả camera tham chiếu. Ngưỡng là `tolerance_s`. Camera lệch khỏi số đông bị quy lỗi, kể cả khi đó là camera tham chiếu. Xét theo thứ tự:

| `type` | Điều kiện | `value` | Khoảng |
| --- | --- | --- | --- |
| `drift` | Nhịp khác đến mức tích lũy vượt ngưỡng trong thời lượng take, và độ lệch ở đầu và cuối chênh nhau vượt ngưỡng | ppm, `(nhịp camera / nhịp trung vị - 1) × 10⁶`; dương là PTS bị giãn ra (các bước dài hơn) | Coverage của camera |
| `offset` | Đầu và cuối cùng lệch một lượng vượt ngưỡng (hai độ lệch chênh nhau không quá ngưỡng) | ms, trung bình độ lệch đầu và cuối; dương là camera muộn | Coverage của camera |
| `missing_coverage` | Bắt đầu muộn hoặc kết thúc sớm quá ngưỡng; mỗi đầu một phát hiện, `at` là `start` hoặc `end` | `null` | Đoạn bị thiếu, nửa mở `[start_s, end_s)` |

Take chỉ còn hai camera thì không biết bên nào sai: `timing_limit` là `two_cameras`, phát hiện có `camera_id` là `null` và `cameras` liệt kê cả hai, `value` tính camera thứ hai so với camera thứ nhất (theo thứ tự inventory). Còn ít hơn hai camera thì không so được: `timing_limit` là `fewer_than_two_cameras`. Các trường hợp khác `timing_limit` là `null`.

Lỗi chỉ được báo cáo, không được hiệu chỉnh trước khi ghép. Offset bằng số nguyên frame vẫn cho `delta_s` bằng 0 ở các dòng đã ghép. **Giới hạn:** QA chỉ dựa vào PTS; nếu nội dung của một camera bị lệch nhưng PTS vẫn đều và bắt đầu, kết thúc đúng lúc thì không phát hiện được. Lệch không quá ngưỡng cũng không được báo.

Thời điểm ghi lấy từ timesync của nguồn ([cách tải](../../data/README.md#tạo-lại)) và chỉ để báo cáo, không dùng để ghép hay gắn cờ:

- Lệnh tìm thư mục cha gần nhất của `uri` (mẫu đầu tiên của take trong inventory) có `takes.json`, rồi đọc `timesync.csv` của capture ghi trong đó. Không đọc file nào khác của capture.
- Frame `i` ứng với dòng dữ liệu `timesync_start_idx + i`, đếm từ 0, không tính dòng tiêu đề và không gồm `timesync_end_idx`. Không cộng 1 vào `timesync_start_idx` như ví dụ trong tài liệu Ego-Exo4D.
- `<camera>_global_time` không tính bằng giây. Số giây của một đơn vị là chênh lệch `<camera tham chiếu>_time` (giây) chia cho chênh lệch `<camera tham chiếu>_global_time`, giữa dòng đầu và dòng cuối của take có đủ hai giá trị. `capture_delta_s` là hiệu hai giá trị `global_time` nhân với số này.
- Timesync là ước lượng của nguồn, với một tốc độ cố định cho mỗi camera, nên không cho thấy drift phi tuyến. Sai số của ước lượng chưa biết.

| `capture_limit` | Ý nghĩa |
| --- | --- |
| `no_timesync` | Không có timesync đọc được cho take, hoặc không có cột của camera |
| `row_count_mismatch` | Số dòng của take khác số frame của camera; camera không có frame nào thì không tính |
| `missing_values` | Timesync thiếu giá trị |

Camera tham chiếu có giới hạn thì các camera khác, nếu không có giới hạn riêng, ghi giới hạn đó.

Có phát hiện mức `error` hoặc mẫu có `decode_error` (xem bên dưới) thì lệnh vẫn xử lý hết mọi take, ghi đủ kết quả rồi trả exit 1. Inventory hoặc Manifest frame thiếu hay sai cấu trúc thì dừng ngay với exit 1.

`temporal build` cũng giải mã một lượt từng mẫu có trong Manifest frame để tìm đứng hình (`freeze`). Frame xám được thu nhỏ về 160×90, rồi so trung bình chênh lệch tuyệt đối với frame liền trước. Frame là frame lặp khi chênh lệch dưới `freeze_threshold` trong [`configs/temporal.yaml`](../../configs/temporal.yaml) (chọn file khác bằng `--config`) và PTS vẫn tăng. Giá trị hiện tại được chọn trên tập chọn ngưỡng của tập đối chứng dựng từ video 4K; đầu vào có độ phân giải khác cần chọn lại.

- Các frame lặp liền nhau gộp thành một phát hiện mức `suspicion`, vì cảnh tĩnh thật cũng có thể như vậy. Chỉ có nghi vấn thì exit 0.
- Khoảng là nửa mở `[start_s, end_s)`: từ frame lặp đầu tiên đến frame khác tiếp theo; không có frame đó thì kết thúc sau frame lặp cuối một bước thời điểm trình chiếu. `value` là số frame lặp.
- Mẫu không giải mã được hết (file mất, hỏng giữa chừng, hoặc số frame khác Manifest frame) được ghi `decode_error` ở mục camera trong báo cáo. Lệnh vẫn kiểm tra phần đã đọc và các mẫu còn lại, ghi đủ kết quả rồi trả exit 1. Lệnh không kiểm tra lại checksum của video.

`outputs/frame_diffs.csv` giữ chênh lệch từng frame, để chọn ngưỡng mà không phải giải mã lại. Mỗi frame đã giải mã có trong Manifest frame là một dòng, theo thứ tự inventory rồi `frame_index`:

| Cột | Ý nghĩa |
| --- | --- |
| `take_id`, `camera_id`, `frame_index` | Frame trong Manifest frame |
| `timestamp_s` | Như Manifest frame; trống nếu thiếu PTS |
| `mean_abs_diff` | Chênh lệch với frame liền trước, tính bằng mức xám 0–255; trống ở frame đầu của mẫu |
