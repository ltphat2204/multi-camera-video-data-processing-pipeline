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

## Tập đối chứng lỗi hình ảnh

Cùng lệnh, với [`configs/visual_faults.yaml`](../../configs/visual_faults.yaml), tạo các ca có lỗi hình ảnh:

```
uv run python -m src.faults build --config configs/visual_faults.yaml
```

Kết quả ghi vào `data/visual_faults/` và `data/fault_labels/visual/` (khóa `output_dir`, `labels_dir` của cấu hình; `--output-dir`, `--labels-dir` được ưu tiên), nên tập M02 không bị đụng tới. Khóa `every_sample` áp mỗi ca cho từng camera của từng take: mỗi ca chỉ gồm một camera đó, và lỗi dài `frames` frame, bắt đầu ở tỷ lệ `at` của video. Cấu hình hiện tại cho 11 ca mỗi mẫu. Ngoài khoảng của nhãn, frame không qua bộ lọc nào; số frame và thời điểm trình chiếu không đổi. Ca `clean` cũng ghi `camera_id`, để biết mẫu nguồn.

| `fault_type` | `level` | Cách tạo |
| --- | --- | --- |
| `blur` | `gauss1`, `gauss2`, `gauss4` | Gauss với σ tính bằng pixel |
| `blur` | `motion21` | Nhòe ngang, trung bình 21 pixel |
| `underexposed` | `-2`, `-3` | Nhân giá trị đã mã hóa gamma (độ chói tính từ mức đen, màu tính từ mức xám) với 2^(EV/2.2), vì EV tính trên ánh sáng tuyến tính |
| `overexposed` | `2`, `3` | Như trên; phần vượt mức trắng bị cắt |
| `occlusion` | `25`, `50` | Vật tối từ cạnh trái, che `level`% bề rộng; viền mềm rộng 5% bề rộng |
| `clean` | trống | Chỉ mã hóa lại; khoảng trống |

## Đánh giá QA thời gian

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

## Đánh giá QA hình ảnh

Đây là lệnh duy nhất của QA hình ảnh đọc nhãn:

```
uv run python -m src.visual evaluate
```

Lệnh đọc:

- `--labels-dir` (mặc định `data/fault_labels/visual`): `labels.csv` của tập đối chứng lỗi hình ảnh và `qr_labels.csv`.
- `--output-dir` (mặc định `outputs/visual_faults`): `visual_report.json` của tập đối chứng.
- `--source-output-dir` (mặc định `outputs`): `visual_report.json` của video gốc.
- `--config` (mặc định [`configs/visual.yaml`](../../configs/visual.yaml)): ngưỡng mà cả hai báo cáo phải dùng.

`--output-dir` còn phải có `visual_scores.csv` của cùng lần chạy. Lệnh không giải mã video và không sửa cấu hình. Làm theo đúng thứ tự, để kết quả đánh giá không bị chỉnh theo đáp án:

1. Tạo tập đối chứng (xem trên) và chạy QA trên tập đó và trên video gốc. `visual build` có thể trả exit 1 ở đây khi có phát hiện mức `error`.

   ```
   uv run python -m src.frames build --inventory data/visual_faults/inventory.csv --output-dir outputs/visual_faults
   uv run python -m src.visual build --inventory data/visual_faults/inventory.csv --output-dir outputs/visual_faults
   uv run python -m src.frames build
   uv run python -m src.visual build
   ```

2. Đề xuất ngưỡng: chạy `visual evaluate`, lấy bốn giá trị `suggested ..._threshold` được in ra. Chưa mở file kết quả.
3. Ghi các giá trị đó vào [`configs/visual.yaml`](../../configs/visual.yaml). Ngưỡng không có đề xuất thì giữ nguyên.
4. Chạy lại hai lệnh `visual build` ở bước 1.
5. Chạy lại `visual evaluate`, lúc này mới xem kết quả đánh giá. Không sửa ngưỡng sau đó.

`qr_labels.csv` do người viết và duyệt, chỉ giữ trên máy. Mỗi dòng là một đoạn điện thoại QR che ống kính (được tính là `occlusion`) trong một video gốc:

| Cột | Ý nghĩa |
| --- | --- |
| `take_id`, `camera_id` | Mẫu gốc, phải có trong báo cáo của video gốc |
| `start_s`, `end_s` | Khoảng nửa mở `[start_s, end_s)` theo thời điểm trình chiếu (giây), `start_s` nhỏ hơn `end_s` |

```
take_id,camera_id,start_s,end_s
<take>,cam01,1.2,3.4
```

Không có đoạn QR nào thì file chỉ gồm dòng tiêu đề.

Một phát hiện đúng khi cùng ca, đúng camera, đúng loại và có IoU với khoảng của nhãn từ 0,5 trở lên. Mỗi nhãn chỉ nhận một phát hiện; mọi phát hiện còn lại là báo động giả, gồm cả đoạn tối tự nhiên. Sai loại tính một báo động giả và một bỏ sót. Ngoại lệ: trong một ca, phát hiện `occlusion` khớp (cùng tiêu chí) một đoạn QR của mẫu nguồn thì không tính đúng hay sai.

`visual_evaluation.json` được ghi vào `--output-dir`, gồm:

- `thresholds`: với mỗi ngưỡng trong cấu hình, giá trị đề xuất (`value`) cùng `tp`, `fp`, `fn`, `precision`, `recall`, `f1` của loại đó tại giá trị này trên tập chọn ngưỡng; `null` nếu không có đề xuất.
- `splits`: với `threshold` và `evaluation`, mỗi loại có `tp`, `fp`, `fn`, `precision`, `recall`, `f1`; mẫu số bằng 0 thì tỷ lệ là `null`.
- `levels`: theo tập, loại và `level` của nhãn: `tp`, `fn`, `recall`.
- `qr`: các đoạn QR chấm một lần trên báo cáo của video gốc, cùng các khóa như một loại trong `splits`. Chỉ xét phát hiện `occlusion`; phát hiện `occlusion` không khớp đoạn QR nào là báo động giả.
- `decode_errors`: mẫu có `decode_error` ở một trong hai báo cáo.

### Đề xuất ngưỡng

Ngưỡng được đề xuất chỉ từ các ca `split = threshold`, bằng điểm trong `visual_scores.csv`, với đúng cách gộp khoảng và cách chấm của lần chạy thật (kể cả bỏ qua đoạn QR). Kết quả của tập đánh giá không ảnh hưởng ngưỡng.

- Mỗi ngưỡng lấy F1 cao nhất của loại tương ứng. Cả một khoảng giá trị cho F1 bằng nhau thì lấy điểm giữa; nhiều khoảng rời nhau cùng F1 thì lấy khoảng rộng nhất (bằng nhau nữa thì khoảng thấp hơn). Nếu điểm giữa cho F1 thấp hơn (do giá trị thử được làm tròn) thì lấy giá trị đã thử trong khoảng, gần điểm giữa nhất.
- Riêng `occlusion_threshold` lấy giá trị thử cao nhất của khoảng đó thay cho điểm giữa. Người đứng gần camera cũng che vài ô nhưng là nội dung bình thường, nên khi F1 bằng nhau thì ưu tiên ít báo động giả, dù dễ bỏ sót vật che nhỏ hơn.
- `occlusion_threshold` được chọn sau cùng, với `blur_threshold` và `overexposed_threshold` vừa đề xuất. Một trong hai không có đề xuất thì `occlusion_threshold` cũng không có.
- Ngưỡng không bắt đúng được ca nào thì không có đề xuất, lệnh in `none` kèm lý do.
- Điểm được làm tròn khi tìm giá trị thử: độ sáng đến số nguyên, `sharpness` 2 chữ số, `occlusion` 4 chữ số.

Quy tắc riêng của `occlusion_threshold` được thêm sau khi đã xem báo động giả trên tập đánh giá và `cam04`. Giá trị vẫn chỉ tính từ tập chọn ngưỡng, nhưng với che khuất thì hai tập kia không còn là phép kiểm tra độc lập. Vì vậy ngưỡng mới được kiểm tra thêm, không chỉnh lại, trên ba take chưa dùng ở đâu: `nus_cpr_06_2`, `indiana_bike_11_11` và `sfu_cooking025_3` (bốn camera exo mỗi take). Ở đó ngưỡng mới vẫn bắt được các vật che chèn vào và ít báo động giả hơn ngưỡng cũ, nhưng không hết: xem [giới hạn](visual.md#giới-hạn-của-phát-hiện-che-khuất). Ba take này không thuộc tập con 9 mẫu và không dùng để chọn ngưỡng; [tập 24 mẫu](../../data/README.md#tập-24-mẫu) có dùng chúng. Ba ngưỡng còn lại không đổi; trên các take này chúng vẫn bắt được hầu hết ca mờ và sai phơi sáng, trừ thiếu sáng nhẹ (−2 EV): xem [giới hạn](visual.md#giới-hạn-của-phát-hiện-sai-phơi-sáng).

Đánh giá xong thì exit 0, dù kết quả cao hay thấp. Đầu vào thiếu, sai cấu trúc, nhãn và báo cáo không cùng danh sách ca, hoặc đoạn QR trỏ tới mẫu không có trong báo cáo thì dừng ngay với exit 1. Lệnh cũng dừng nếu kết quả đã cũ (theo thời gian sửa file): `labels.csv` mới hơn `frames.csv` của tập đối chứng, hoặc `frames.csv` mới hơn `visual_report.json` cùng thư mục; ở tập đối chứng, `visual_scores.csv` phải nằm giữa hai file này. Lệnh cũng dừng nếu `thresholds` trong một trong hai báo cáo khác cấu hình, nên đổi ngưỡng thì phải chạy lại `visual build` trên cả hai. Kết quả đánh giá chỉ giữ trên máy.
