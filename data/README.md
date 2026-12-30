# Dữ liệu

Trong thư mục này, Git chỉ theo dõi file README. Video, metadata nguồn và inventory nằm trên máy.

## Nguồn và quyền sử dụng

- Nguồn: [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/), phiên bản v2, video gốc 3840×2160.
- Phải ký thỏa thuận cấp phép trước khi tải; xem [hướng dẫn truy cập](https://docs.ego-exo4d-data.org/getting-started/). Mỗi người dùng phải tự xin quyền.
- Thỏa thuận cấm cung cấp dữ liệu cho bên thứ ba, kể cả một phần. Không công bố video, metadata nguồn, checksum, inventory hay báo cáo kiểm tra.
- Theo thỏa thuận, hình ảnh và video chỉ được xuất hiện trong công bố nghiên cứu, học thuật hoặc website của công bố đó. Riêng repo này được Lab22 cho phép thêm một số việc, nêu ở bảng dưới.
- Chỉ được sao chép hoặc sửa dữ liệu trong phạm vi mục đích được cấp phép. Vi phạm làm giấy phép tự chấm dứt và phải xóa mọi bản dữ liệu.
- Công bố dựa trên dataset phải trích dẫn: Ego-Exo4D: Understanding Skilled Human Activity from First- and Third-Person Perspectives. https://arxiv.org/abs/2311.18259

| Việc | Được phép |
|---|---|
| Dùng tên "Ego-Exo4D" trong tài liệu để chỉ nguồn dữ liệu, kèm trích dẫn | Có |
| Công khai tên take và camera đã chọn | Có |
| Công khai SHA-256 của video | Không |
| Tạo bản sao video có lỗi nhân tạo để thử nghiệm, chỉ giữ trên máy | Có |
| Đưa vài frame tĩnh vào README hoặc demo | Có |
| Phân phối video cho bên thứ ba hoặc lên Internet, kể cả bản đã chèn lỗi | Không |

## Tập con

Lựa chọn nằm trong [`configs/subset.yaml`](../configs/subset.yaml): 3 take, mỗi take 3 camera exo, tổng cộng 9 mẫu (khoảng 485 MB).

| Take | Camera |
|---|---|
| `cmu_bike02_4` | `cam01`, `cam02`, `cam03` |
| `cmu_bike08_5` | `cam01`, `cam02`, `cam03` |
| `georgiatech_covid_14_7` | `cam01`, `cam02`, `cam03` |

Mọi video khác trong `data/raw/` không thuộc tập con này, gồm `cam04` và các bản trong `downscaled/`. [Tập 24 mẫu](#tập-24-mẫu) dùng thêm `cam04` và ba take khác.

## Tạo lại

Chạy từ gốc repo, sau khi [cài đặt](../README.md#cài-đặt).

1. Đặt API key của Lab22 vào biến môi trường `LAB22_API_KEY` của phiên terminal hiện tại. Không ghi key vào file trong repo. Với PowerShell, lệnh sau hỏi key mà không hiện hay lưu nó:

   ```powershell
   $env:LAB22_API_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Lab22 key' -AsSecureString)).Password
   ```

2. Tải metadata và video. Công cụ không lọc được theo camera nên lấy cả `cam04` (12 video, khoảng 671 MB):

   ```
   uvx lab22@0.1.4 download egoexo4d -o data/raw/egoexo4d --parts takes --metadata --uids cmu_bike02_4 cmu_bike08_5 georgiatech_covid_14_7 --views exo
   ```

3. Lập `data/inventory.csv`. Lệnh đối chiếu MD5 từng video với manifest nguồn và không ghi gì nếu có file thiếu hoặc sai:

   ```
   uv run python -m src.inventory build --config configs/subset.yaml
   ```

4. Kiểm tra đầu vào và ghi `outputs/inventory_report.json`:

   ```
   uv run python -m src.inventory check
   ```

   Lệnh trả exit 1 nếu có mẫu lỗi hoặc take còn dưới hai camera hợp lệ. Xem [cấu trúc inventory và mã lỗi](../docs/technicals/inventory.md).

5. Tải timesync để `temporal build` báo lệch [thời điểm ghi](../GLOSSARY.md). Bỏ qua bước này thì lệnh vẫn chạy, để trống `capture_delta_s`:

   ```
   uvx lab22@0.1.4 download egoexo4d -o data/raw/egoexo4d --parts captures --no-metadata --uids cmu_bike02_4 cmu_bike08_5 georgiatech_covid_14_7
   ```

   Lần tải này kèm `post_surveys.csv` (khảo sát người tham gia); pipeline không đọc file đó. Số liệu timesync là dữ liệu nguồn: chỉ giữ trên máy, không đưa vào repo, issue hay PR.

## Tập 24 mẫu

Dùng để chạy pipeline ở quy mô lớn hơn: 6 take, mỗi take `cam01` đến `cam04`, khai báo trong [`configs/subset_24.yaml`](../configs/subset_24.yaml). Ba take thêm vào là `indiana_bike_11_11`, `nus_cpr_06_2` và `sfu_cooking025_3`, vốn là tập kiểm tra riêng của M03. Ngưỡng QA không đổi.

1. Làm bước 1 và 2 ở [Tạo lại](#tạo-lại), rồi tải ba take còn lại nếu chưa có:

   ```
   uvx lab22@0.1.4 download egoexo4d -o data/raw/egoexo4d --parts takes --metadata --uids indiana_bike_11_11 nus_cpr_06_2 sfu_cooking025_3 --views exo
   ```

2. Lập inventory riêng, không ghi đè `data/inventory.csv`. Có video không khớp manifest nguồn thì lệnh báo tên mẫu và không ghi gì: phải tải lại video đó, không bỏ nó khỏi tập.

   ```
   uv run python -m src.inventory build --config configs/subset_24.yaml --output data/inventory_24.csv
   ```

3. Kiểm tra đầu vào:

   ```
   uv run python -m src.inventory check --inventory data/inventory_24.csv --output outputs/inventory_24_report.json
   ```

Cấu hình pipeline là [`configs/pipeline_24.yaml`](../configs/pipeline_24.yaml), ghi kết quả vào `outputs/pipeline_24/`.

## Tập lỗi của pipeline

Dùng để thử pipeline với đầu vào lẫn lộn: 6 take giả, mỗi take 3 camera, đều dựng từ `cmu_bike02_4`. Các ca lấy lại từ [tập đối chứng](../docs/technicals/evaluation.md) của M02 và M03 bằng `uri`, không sao chép video. File video mới duy nhất là bản cắt cụt.

| Take | Ca | Camera có lỗi | Kết quả dự kiến của camera đó |
|---|---|---|---|
| `m05_1` | Sạch | Không có | Không có lỗi chắc chắn |
| `m05_2` | Camera thiếu | `cam01` | Bị loại: `missing_file` |
| `m05_3` | Lỗi timestamp: offset 100 ms | `cam01` | `fail`, phát hiện `offset` |
| `m05_4` | Ảnh kém chất lượng: mờ và thiếu sáng | `cam02`, `cam03` | `review`, phát hiện `blur` và `underexposed` |
| `m05_5` | Video bị cắt cụt | `cam02` | `fail`, lỗi giải mã `unreadable`; vẫn nằm trong bản phát hành |
| `m05_6` | Sai checksum | `cam02` | Bị loại: `checksum_mismatch` |

- Mỗi ca hình ảnh của M03 chỉ có một camera, nên `m05_4` ghép chúng với `cam01` của ca sạch M02. Hai tập được mã hóa như nhau nên so được thời gian.
- Bản cắt cụt là nửa đầu của file. Chỉ mục của MP4 nằm ở cuối file nên bị mất, vì vậy không đọc được frame nào. Checksum trong inventory là của chính bản cắt cụt, để ca này không thành sai checksum.
- Mẫu sai checksum là một video nguyên vẹn, chỉ có `sha256` trong inventory bị đổi thành toàn số 0.

1. Tạo hai tập đối chứng nếu chưa có. Đã có thì không chạy lại, vì lệnh ghi đè video:

   ```
   uv run python -m src.faults build
   uv run python -m src.faults build --config configs/visual_faults.yaml
   ```

2. Tạo bản cắt cụt và inventory. Chạy bằng PowerShell; lệnh dừng nếu thư mục `data/pipeline_faults/` đã có:

   ```powershell
   @'
   import csv
   from pathlib import Path

   from src.inventory import COLUMNS, file_digest, load_inventory

   known = {
       (row["take_id"], row["camera_id"]): row
       for name in ("faults", "visual_faults")
       for row in load_inventory(f"data/{name}/inventory.csv")
   }
   cameras = ("cam01", "cam02", "cam03")
   clean = dict.fromkeys(cameras, "case_f0ce1920")
   takes = {
       "m05_1": clean,
       "m05_2": dict.fromkeys(cameras, "case_92ddd037"),
       "m05_3": dict.fromkeys(cameras, "case_c45a5269"),
       "m05_4": clean | {"cam02": "case_1a241b39", "cam03": "case_339e55a5"},
       "m05_5": clean,
       "m05_6": clean,
   }
   rows = {
       (take, camera): known[case, camera] | {"take_id": take}
       for take, cases in takes.items()
       for camera, case in cases.items()
   }

   folder = Path("data/pipeline_faults")
   folder.mkdir()
   video = Path(rows["m05_5", "cam02"]["uri"]).read_bytes()
   cut = folder / "cam02_cut.mp4"
   cut.write_bytes(video[: len(video) // 2])
   rows["m05_5", "cam02"] |= {"uri": cut.as_posix(), "sha256": file_digest(cut, "sha256")}
   rows["m05_6", "cam02"]["sha256"] = "0" * 64

   with open(folder / "inventory.csv", "x", encoding="utf-8", newline="") as file:
       writer = csv.DictWriter(file, COLUMNS, lineterminator="\n")
       writer.writeheader()
       writer.writerows(rows.values())
   '@ | uv run python -
   ```

3. **Trước khi chạy pipeline**, ghi kết quả dự kiến của từng mẫu vào `data/fault_labels/pipeline/expected.csv`, gồm `take_id`, `camera_id`, `excluded` (lý do bị loại), `qa_status` và `findings`. Không bước nào của pipeline đọc file này. Không sửa file sau khi đã xem kết quả.

   Camera không có lỗi chèn vào vẫn có thể có nghi vấn tự nhiên từ video nguồn; lấy từ kết quả QA đã có của `cmu_bike02_4`.

Cấu hình pipeline là [`configs/pipeline_faults.yaml`](../configs/pipeline_faults.yaml), không khai báo tập con vì các take là giả. Kết quả ghi vào `outputs/pipeline_faults/`; bản phát hành ở đó chỉ để thử, không bàn giao.

## Quy ước thư mục

- `data/raw/`: dữ liệu gốc, không sửa.
- `data/faults/`: bản sao video đã chèn lỗi.
- `data/visual_faults/`: bản sao video đã chèn lỗi hình ảnh.
- `data/pipeline_faults/`: inventory của [tập lỗi của pipeline](#tập-lỗi-của-pipeline) và bản sao video bị cắt cụt.
- `data/fault_labels/`: nhãn của các lỗi đó, gồm `data/fault_labels/visual/` cho lỗi hình ảnh và `data/fault_labels/pipeline/` cho kết quả dự kiến của tập lỗi. QA không được đọc thư mục này.

Các thư mục lỗi và nhãn được tạo khi milestone M02, M03 và M05 cần. M02 tạo bằng `uv run python -m src.faults build`; M03 thêm `--config configs/visual_faults.yaml`.
