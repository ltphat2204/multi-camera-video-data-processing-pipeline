# QA hình ảnh

Chấm điểm từng frame của mọi mẫu trong inventory, gộp thành phát hiện theo khoảng thời gian và đưa ra kết luận cho từng camera:

```
uv run python -m src.visual build
```

Lệnh nhận `--inventory`, `--output-dir` và `--config` (mặc định [`configs/visual.yaml`](../../configs/visual.yaml)). Lệnh đọc Manifest frame `frames.csv` và báo cáo `frames_report.json` trong thư mục đó, nên chạy `frames build` trước. Camera trong Manifest frame mà không có trong inventory bị bỏ qua. Lệnh không kiểm tra lại checksum của video.

## Điểm của frame

Mỗi frame được giải mã theo luồng và chấm trên ảnh xám toàn dải (0–255) ở độ phân giải gốc. `outputs/visual_scores.csv` có một dòng cho mỗi frame đã giải mã có trong Manifest frame:

| Cột | Ý nghĩa |
| --- | --- |
| `take_id`, `camera_id`, `frame_index` | Frame trong Manifest frame |
| `timestamp_s` | Thời điểm trình chiếu; trống nếu thiếu PTS |
| `brightness` | Độ sáng trung bình |
| `black_ratio` | Tỷ lệ pixel đen (≤ 5) |
| `clipped_ratio` | Tỷ lệ pixel cháy (≥ 250) |

## Phát hiện

| `type` | Frame bị gắn cờ khi | `value` | Mức `error` khi |
| --- | --- | --- | --- |
| `underexposed` | `brightness` dưới `underexposed_threshold` | Độ sáng thấp nhất trong khoảng | Có frame với `black_ratio` từ 90% |
| `overexposed` | `brightness` trên `overexposed_threshold` | Độ sáng cao nhất trong khoảng | Có frame với `clipped_ratio` từ 90% |

Các trường hợp khác là mức `suspicion`. Hai ngưỡng hiện tại là giá trị tạm, chưa được chọn trên tập đối chứng.

- Khoảng là nửa mở `[start_s, end_s)` theo thời điểm trình chiếu: từ frame đầu bị gắn cờ đến frame không bị gắn cờ kế tiếp; frame cuối video kéo dài bằng bước liền trước. Frame thiếu PTS bị bỏ qua.
- Hai đoạn cùng loại cách nhau dưới 0,2 giây được nối, sau đó đoạn ngắn hơn 0,1 giây bị bỏ, kể cả đoạn đen hoàn toàn.

## Báo cáo và kết luận

`outputs/visual_report.json` có `takes`, mỗi take gồm `take_id` và:

- `cameras`: `camera_id`, `verdict` và `decode_error` (chỉ có khi mẫu không chấm được trọn vẹn).
- `findings`: cùng cấu trúc với [QA thời gian](temporal.md): `camera_id`, `type`, `severity`, `start_s`, `end_s`, `value`.

| `verdict` | Điều kiện |
| --- | --- |
| `fail` | Có phát hiện mức `error` |
| `review` | Chỉ có nghi vấn |
| `pass` | Không có phát hiện |
| `null` | Mẫu không chấm được trọn vẹn và không có phát hiện mức `error` |

Mẫu không chấm được trọn vẹn khi không có frame trong Manifest frame, có trong `errors` của `frames_report.json` (kể cả frame hỏng mà decoder vẫn trả về), hoặc lần giải mã này lỗi hay cho số frame khác Manifest frame. Phần đọc được vẫn được chấm.

Exit 1 khi có phát hiện mức `error` hoặc có mẫu không chấm được trọn vẹn, sau khi đã xử lý mọi take và ghi đủ kết quả. Chỉ có nghi vấn thì exit 0. Cấu hình, inventory, Manifest frame hoặc `frames_report.json` thiếu hay sai cấu trúc thì dừng ngay với exit 1.

## Contact sheet

Mỗi take có phát hiện có một ảnh `outputs/visual_contact_sheets/<take>.jpg`, tách khỏi `outputs/contact_sheets/` của [`frames build`](frames.md). Mỗi phát hiện là một hàng gồm frame đầu, giữa và cuối trong khoảng; phát hiện chỉ có một hoặc hai frame thì lặp lại frame. Mỗi ô ghi camera, `type` và thời điểm trình chiếu (giây, làm tròn 3 chữ số). Các hàng theo thứ tự camera trong inventory. Take có trong inventory mà không còn phát hiện thì ảnh cũ của nó bị xóa.

Contact sheet chứa hình ảnh từ dataset: chỉ giữ trên máy, không công khai, không commit, không đính kèm vào issue hay PR.

Bảng điểm và báo cáo chứa số đo từ dataset: chỉ giữ trên máy. Xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).
