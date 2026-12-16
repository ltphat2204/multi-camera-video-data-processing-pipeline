# Multi-Camera Video Data Processing Pipeline

Pipeline offline thu nhận, giải mã, kiểm tra và đóng gói video nhiều góc nhìn thành dataset có phiên bản, sẵn sàng cho các project machine learning phía sau.

## Vấn đề

Dữ liệu nhiều camera không thể đưa thẳng vào mô hình nếu định dạng, dấu thời gian và chất lượng chưa được kiểm chứng. Project này kiểm tra cả ba, rồi bàn giao dữ liệu qua một hợp đồng chung để các project tiếp theo không phải phụ thuộc vào mã nội bộ của pipeline.

## Pipeline

```mermaid
flowchart LR
    A[Raw recordings] --> B[Inventory]
    B --> C[Decode / thời điểm trình chiếu]
    C --> D[Temporal QA]
    D --> E[Visual QA]
    E --> F[Versioned manifest]
    F --> G[Release]
```

- **Input:** MP4 nhiều camera, metadata take/camera, dữ liệu thời gian và cảm biến nếu có.
- **Output:** manifest có phiên bản, bảng metadata và QA theo take/camera/interval, đường dẫn video, báo cáo kiểm chứng.

## Trọng tâm kỹ thuật

- **Thời gian của video:** đọc PTS và time base, không coi số thứ tự frame là thời điểm ghi.
- **Tính toàn vẹn thời gian:** ghép quan sát giữa các camera theo thời điểm trình chiếu; phát hiện frame gap, frame trùng, camera thiếu, offset và drift.
- **Chất lượng hình ảnh:** chấm điểm blur và exposure, đánh giá che khuất khi cần, tổng hợp lỗi thành khoảng thời gian.
- **Đóng gói dữ liệu:** Parquet, manifest có phiên bản, checksum và provenance.
- **Khả năng chạy lại:** xử lý theo luồng, chạy từ cấu hình, đối chiếu kết quả giữa các lần chạy.

## Công nghệ

Python · FFmpeg/FFprobe · PyAV · OpenCV · PyArrow/Parquet

## Dữ liệu

Nguồn chính là một tập con nhỏ của [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/). Repo không chứa dữ liệu và không công bố video hạn chế quyền.

Trích dẫn: Ego-Exo4D: Understanding Skilled Human Activity from First- and Third-Person Perspectives. https://arxiv.org/abs/2311.18259

## Cài đặt

Yêu cầu: [uv](https://docs.astral.sh/uv/) và [FFmpeg](https://ffmpeg.org/download.html) 8.1, có `ffmpeg` và `ffprobe` trong PATH.

```
uv sync --locked
```

Tải dữ liệu, lập inventory và kiểm tra đầu vào theo [`data/README.md`](data/README.md).

Kiểm tra công cụ, thư viện và giải mã frame đầu của hai video trong [`configs/smoke.yaml`](configs/smoke.yaml):

```
uv run python -m src.smoke --config configs/smoke.yaml
```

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

Contact sheet chứa hình ảnh từ dataset. Chỉ giữ contact sheet trên máy: không commit, không đính kèm vào issue hay PR. Lab22 chỉ cho phép đưa vài frame tĩnh vào README hoặc demo; xem [quyền sử dụng](data/README.md#nguồn-và-quyền-sử-dụng).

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

`temporal_report.json` có `takes`, mỗi take gồm `take_id`, `reference_camera_id`, `tolerance_s`, `timing_limit` (xem bên dưới) và:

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

Thời điểm ghi lấy từ timesync của nguồn ([cách tải](data/README.md#tạo-lại)) và chỉ để báo cáo, không dùng để ghép hay gắn cờ:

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

`temporal build` cũng giải mã một lượt từng mẫu có trong Manifest frame để tìm đứng hình (`freeze`). Frame xám được thu nhỏ về 160×90, rồi so trung bình chênh lệch tuyệt đối với frame liền trước. Frame là frame lặp khi chênh lệch dưới `freeze_threshold` trong [`configs/temporal.yaml`](configs/temporal.yaml) (chọn file khác bằng `--config`) và PTS vẫn tăng. Giá trị hiện tại được chọn trên tập chọn ngưỡng của tập đối chứng dựng từ video 4K; đầu vào có độ phân giải khác cần chọn lại.

- Các frame lặp liền nhau gộp thành một phát hiện mức `suspicion`, vì cảnh tĩnh thật cũng có thể như vậy. Chỉ có nghi vấn thì exit 0.
- Khoảng là nửa mở `[start_s, end_s)`: từ frame lặp đầu tiên đến frame khác tiếp theo; không có frame đó thì kết thúc sau frame lặp cuối một bước thời điểm trình chiếu. `value` là số frame lặp.
- Mẫu không giải mã được hết (file mất, hỏng giữa chừng, hoặc số frame khác Manifest frame) được ghi `decode_error` ở mục camera trong báo cáo. Lệnh vẫn kiểm tra phần đã đọc và các mẫu còn lại, ghi đủ kết quả rồi trả exit 1. Lệnh không kiểm tra lại checksum của video.

`outputs/frame_diffs.csv` giữ chênh lệch từng frame, để chọn ngưỡng mà không phải giải mã lại. Mỗi frame đã giải mã có trong Manifest frame là một dòng, theo thứ tự inventory rồi `frame_index`:

| Cột | Ý nghĩa |
| --- | --- |
| `take_id`, `camera_id`, `frame_index` | Frame trong Manifest frame |
| `timestamp_s` | Như Manifest frame; trống nếu thiếu PTS |
| `mean_abs_diff` | Chênh lệch với frame liền trước, tính bằng mức xám 0–255; trống ở frame đầu của mẫu |

Tạo tập đối chứng có lỗi biết trước từ video 4K gốc của tập con, theo [`configs/faults.yaml`](configs/faults.yaml):

```
uv run python -m src.faults build
```

Mỗi ca là một take giả tên `case_<mã>`, gồm đủ camera của take nguồn, có đúng một lỗi ở một camera hoặc không có lỗi. Mọi camera được mã hóa lại như nhau, với time base 1/1000000. Lệnh đối chiếu MD5 của mọi video nguồn với manifest nguồn và không tạo gì nếu có file sai; lệnh cũng từ chối ghi vào `data/raw/`, và từ chối ghi đè `inventory.csv` trong `--output-dir` nếu file đó không do `faults build` tạo. Dùng `--config`, `--subset`, `--output-dir` và `--labels-dir` để đổi đường dẫn.

- `data/faults/<ca>/<camera>.mp4` và `data/faults/inventory.csv`: đầu vào của QA, cùng cấu trúc với `data/inventory.csv`. Ca camera thiếu vẫn có dòng trong inventory nhưng không có file, nên lệnh `frames build` sau báo `missing_file` và trả exit 1:

  ```
  uv run python -m src.frames build --inventory data/faults/inventory.csv --output-dir outputs/faults
  ```

- `data/fault_labels/labels.csv`: chỉ dùng để đánh giá. Cột gồm `take_id` (tên ca), `source_take_id`, `camera_id`, `fault_type`, `level`, `start_s`, `end_s`, `split`. `split` là `threshold` (ca từ `threshold_take`, dùng để chọn ngưỡng) hoặc `evaluation`.

| `fault_type` | `level` | Khoảng `[start_s, end_s)`, theo giây trên trục thời gian của video nguồn |
| --- | --- | --- |
| `missing_camera` | trống | Cả video |
| `frame_gap` | số frame bị mất | Từ frame mất đầu tiên đến frame còn lại kế tiếp |
| `freeze` | số frame lặp lại frame ngay trước đoạn | Từ frame lặp đầu tiên đến frame bình thường kế tiếp |
| `offset` | ms, cộng vào mọi thời điểm | Cả video |
| `drift` | ppm, mọi thời điểm nhân với `1 + level/10⁶` | Cả video |
| `missing_coverage` | số frame bị mất ở đầu hoặc cuối | Đoạn bị mất; `start_s` bằng thời điểm frame đầu nếu mất ở đầu |
| `clean` | trống | Trống, cùng với `camera_id` |

Đánh giá QA trên tập đối chứng. Đây là lệnh duy nhất đọc nhãn:

```
uv run python -m src.temporal evaluate
```

Lệnh đọc `temporal_report.json` và `frame_diffs.csv` trong `--output-dir` (mặc định `outputs/faults`) cùng `labels.csv` trong `--labels-dir` (mặc định `data/fault_labels`), rồi ghi `temporal_evaluation.json` vào `--output-dir`. Lệnh không giải mã video và không sửa cấu hình. Làm theo đúng thứ tự, để kết quả đánh giá không bị chỉnh theo đáp án:

1. Tạo tập đối chứng và chạy QA trên đó. `frames build` và `temporal build` trả exit 1 ở đây là bình thường, vì tập có ca lỗi.

   ```
   uv run python -m src.faults build
   uv run python -m src.frames build --inventory data/faults/inventory.csv --output-dir outputs/faults
   uv run python -m src.temporal build --inventory data/faults/inventory.csv --output-dir outputs/faults
   ```

2. Đề xuất ngưỡng: chạy `temporal evaluate`, lấy giá trị `suggested freeze_threshold` được in ra. Chưa mở file kết quả.
3. Ghi giá trị đó vào `freeze_threshold` trong `configs/temporal.yaml`.
4. Chạy lại `temporal build` như ở bước 1.
5. Chạy lại `temporal evaluate`, lúc này mới xem kết quả đánh giá. Không sửa ngưỡng sau đó.

`temporal_evaluation.json` gồm:

- `freeze_threshold`: ngưỡng đề xuất (`value`) cùng `tp`, `fp`, `fn`, `precision`, `recall`, `f1` của đứng hình tại ngưỡng đó, chỉ tính trên tập chọn ngưỡng từ `frame_diffs.csv`. Các giá trị được thử nằm ngay trên chênh lệch của từng frame lặp có nhãn; F1 bằng nhau thì lấy ngưỡng cao nhất. `null` nếu không ngưỡng nào bắt đúng được đoạn nào.
- `splits`: với `threshold` và `evaluation`, mỗi loại phát hiện có số đúng (`tp`), báo động giả (`fp`), bỏ sót (`fn`), `precision` và `recall`; mẫu số bằng 0 thì tỷ lệ là `null`.
- `estimates`: mỗi offset hoặc drift phát hiện đúng có giá trị chèn (`injected`), giá trị ước lượng (`estimated`) và `error = estimated - injected` (ms với offset, ppm với drift).
- `decode_errors`: mẫu có `decode_error` trong báo cáo QA; đứng hình ở đó chỉ được kiểm tra trên phần đã đọc.

Một phát hiện đúng khi cùng ca, đúng camera và đúng loại; `frame_gap` và `freeze` còn phải có IoU với khoảng của nhãn từ 0,5 trở lên. Mỗi nhãn chỉ nhận một phát hiện; mọi phát hiện còn lại là báo động giả, gồm cả phát hiện ở ca sạch, đứng hình tự nhiên và sai loại (sai loại còn tính một bỏ sót). Phát hiện giữa hai camera (`camera_id` là `null`) không chỉ ra camera nào sai nên không bao giờ được tính là đúng.

Đánh giá xong thì exit 0, dù kết quả cao hay thấp. Đầu vào thiếu, sai cấu trúc, hoặc nhãn và báo cáo không cùng danh sách ca thì dừng ngay với exit 1. Lệnh cũng dừng nếu kết quả đã cũ: `labels.csv` mới hơn `frames.csv`, hoặc `frames.csv` mới hơn `temporal_report.json` (theo thời gian sửa file), nên sau `faults build` phải chạy lại cả `frames build` và `temporal build`. Kết quả đánh giá chỉ giữ trên máy.

Chạy test (không cần dữ liệu Ego-Exo4D):

```
uv run pytest
```

## Lộ trình

- [x] [M00A: Project Setup](docs/milestone/M00A-project-setup.md)
- [x] [M00B: Dataset Setup](docs/milestone/M00B-dataset-setup.md)
- [x] [M01: Video Inspection & Decoding](docs/milestone/M01-video-inspection-decoding.md)
- [x] [M02: Multi-Camera Ingestion & Temporal Integrity](docs/milestone/M02-temporal-integrity.md)
- [ ] [M03: Visual Quality Assessment](docs/milestone/M03-visual-quality.md)
- [ ] [M04: Dataset Storage & Packaging](docs/milestone/M04-storage-packaging.md)
- [ ] [M05: Integrated Pipeline & Benchmark](docs/milestone/M05-integrated-pipeline.md)
