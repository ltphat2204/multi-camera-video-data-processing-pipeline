# QA hình ảnh

Chấm điểm từng frame của mọi mẫu trong inventory, gộp thành phát hiện theo khoảng thời gian và đưa ra kết luận hình ảnh cho từng camera:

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
| `sharpness` | Điểm nét so với mức thường của camera (khoảng 1 là bình thường); trống nếu video không có texture hoặc frame không được so |
| `occlusion` | Tỷ lệ ô được dùng đã mất texture (0–1); trống như `sharpness` |

### Điểm nét

1. Chia frame thành lưới 16×9. Năng lượng texture của mỗi ô là trung bình bình phương Laplacian, chia cho bình phương độ sáng trung bình của cả frame, để ảnh tối mà nét không bị coi là mờ.
2. Mức thường của một ô là trung vị của chính ô đó trên mọi frame giải mã được của video. Chỉ dùng nửa số ô có mức thường cao nhất, vì ô ít texture chủ yếu là nhiễu.
3. `sharpness` là phân vị 90 của tỷ lệ năng lượng / mức thường trên các ô được dùng. Mờ làm mọi ô tụt, còn vật che một phần khung hình thì vẫn chừa lại ô nét.

`occlusion` là tỷ lệ ô được dùng có năng lượng dưới 10% mức thường của chính ô đó.

Chỉ giá trị 16×9 của mỗi frame được giữ trong bộ nhớ.

## Phát hiện

| `type` | Frame bị gắn cờ khi | `value` | Mức `error` khi |
| --- | --- | --- | --- |
| `underexposed` | `brightness` dưới `underexposed_threshold` | Độ sáng thấp nhất trong khoảng | Có frame với `black_ratio` từ 90% |
| `overexposed` | `brightness` trên `overexposed_threshold` | Độ sáng cao nhất trong khoảng | Có frame với `clipped_ratio` từ 90% |
| `blur` | `sharpness` dưới `blur_threshold` (mất nét hoặc nhòe chuyển động) | `sharpness` thấp nhất trong khoảng | Không bao giờ |
| `occlusion` | `occlusion` trên `occlusion_threshold`, và frame không bị gắn cờ `blur` hay `overexposed` | `occlusion` cao nhất trong khoảng | Không bao giờ |

Ống kính bị che kín được báo `blur`, kèm `underexposed` nếu ảnh tối; không có loại riêng.

Các trường hợp khác là mức `suspicion`. Các ngưỡng trong `configs/visual.yaml` đã khóa, được chọn trên tập chọn ngưỡng. `occlusion_threshold` đã được chọn lại một lần sau khi xem kết quả đánh giá; cách chọn và lý do ở [hướng dẫn đánh giá](evaluation.md#đề-xuất-ngưỡng).

- Khoảng là nửa mở `[start_s, end_s)` theo thời điểm trình chiếu: từ frame đầu bị gắn cờ đến frame không bị gắn cờ kế tiếp; frame cuối video kéo dài bằng bước liền trước. Frame thiếu PTS bị bỏ qua.
- Hai đoạn cùng loại cách nhau dưới 0,2 giây được nối, sau đó đoạn ngắn hơn 0,1 giây bị bỏ, kể cả đoạn đen hoàn toàn.

## Báo cáo và kết luận

`outputs/visual_report.json` có `thresholds` (bốn ngưỡng đã dùng) và `takes`, mỗi take gồm `take_id` và:

- `cameras`: `camera_id`, `verdict`, `usual_sharpness` (trung vị mức thường của các ô được dùng; thấp bất thường so với camera tương tự gợi ý mất nét suốt video; bằng 0 là không có texture, không có trường này là không chấm được frame nào), `decode_error` (chỉ có khi mẫu không chấm được trọn vẹn), `texture_error` (chỉ có khi video không có texture nên không chấm được mờ và che khuất) và `sheet_error` (chỉ có khi lần giải mã để vẽ contact sheet lỗi hoặc thiếu frame; hàng của camera đó bị bỏ khỏi contact sheet).
- `findings`: cùng cấu trúc với [QA thời gian](temporal.md): `camera_id`, `type`, `severity`, `start_s`, `end_s`, `value`.

| `verdict` | Điều kiện |
| --- | --- |
| `fail` | Có phát hiện mức `error` |
| `review` | Chỉ có nghi vấn |
| `pass` | Không có phát hiện |
| `null` | Mẫu không chấm được trọn vẹn hoặc không có texture, và không có phát hiện mức `error` |

`verdict` chỉ xét hình ảnh, nên camera `pass` ở đây vẫn có thể lỗi giải mã hoặc lỗi thời gian. Kết luận QA chung của camera là `qa_status` trong [bản phát hành](release.md#kết-luận-qa).

Mẫu không chấm được trọn vẹn khi không có frame trong Manifest frame, có trong `errors` của `frames_report.json` (kể cả frame hỏng mà decoder vẫn trả về), hoặc lần giải mã này lỗi hay cho số frame khác Manifest frame. Phần đọc được vẫn được chấm.

Exit 1 khi có phát hiện mức `error`, `decode_error`, `texture_error` hoặc `sheet_error`, sau khi đã xử lý mọi take và ghi đủ kết quả. Chỉ có nghi vấn thì exit 0. Cấu hình, inventory, Manifest frame hoặc `frames_report.json` thiếu hay sai cấu trúc thì dừng ngay với exit 1.

## Giới hạn của phát hiện mờ

- Không phát hiện được camera mất nét suốt video (hoặc mờ quá nửa thời lượng), vì khi đó mờ là mức thường. Xem `usual_sharpness`.
- Cách so với mức thường của từng ô giả định camera đứng yên.
- Nhòe nhẹ có thể vẫn trên `blur_threshold` mà bị báo `occlusion`, vì các ô ít nét hơn mất texture trước.
- Không phân biệt được ống kính bị che kín với mờ rất nặng. Frame cháy sáng mất texture cũng bị báo `blur`.

## Giới hạn của phát hiện sai phơi sáng

- Thường bỏ sót thiếu sáng nhẹ (khoảng −2 EV) ở cảnh vốn sáng. Ngưỡng là một mức độ sáng cố định, không so với mức thường của camera, nên cảnh sáng bị tối đi vẫn có thể nằm trên ngưỡng. Ngưỡng được giữ thấp để cảnh tối tự nhiên không bị báo oan.

## Giới hạn của phát hiện che khuất

- Không phân biệt được người với vật che, chỉ dựa vào tỷ lệ ô bị che. Người đứng rất gần camera vẫn có thể bị báo `occlusion`, và có thể che nhiều ô hơn một điện thoại QR thật, nên không ngưỡng nào tách được hết hai trường hợp. Ngược lại, vật che nhỏ hoặc chỉ hiện trong khoảng 0,1 giây có thể bị bỏ sót.
- Dễ bỏ sót vật che trên tường trơn, vì phần bị che vốn không có nhiều texture để mất.
- Không phát hiện được vật che quá nửa thời lượng, vì khi đó vật che là mức thường.
- Ống kính bị che kín không được báo `occlusion` mà là `blur`.
- Giả định camera đứng yên, như phát hiện mờ.

## Contact sheet

Mỗi take có phát hiện có một ảnh `outputs/visual_contact_sheets/<take>.jpg`, tách khỏi `outputs/contact_sheets/` của [`frames build`](frames.md). Mỗi phát hiện là một hàng gồm frame đầu, giữa và cuối trong khoảng; phát hiện chỉ có một hoặc hai frame thì lặp lại frame. Mỗi ô ghi camera, `type` và thời điểm trình chiếu (giây, làm tròn 3 chữ số). Các hàng theo thứ tự camera trong inventory. Take có trong inventory mà không còn phát hiện thì ảnh cũ của nó bị xóa.

Contact sheet chứa hình ảnh từ dataset: chỉ giữ trên máy, không công khai, không commit, không đính kèm vào issue hay PR.

Bảng điểm và báo cáo chứa số đo từ dataset: chỉ giữ trên máy. Xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).
