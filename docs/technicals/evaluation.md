# Tập đối chứng và đánh giá

Tạo tập đối chứng có lỗi biết trước từ video 4K gốc của tập con, theo [`configs/faults.yaml`](../../configs/faults.yaml):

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
