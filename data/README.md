# Dữ liệu

Trong thư mục này, Git chỉ theo dõi file README. Video, metadata nguồn và inventory nằm trên máy.

## Nguồn và quyền sử dụng

- Nguồn: [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/), phiên bản v2, video gốc 3840×2160.
- Phải ký thỏa thuận cấp phép trước khi tải; xem [hướng dẫn truy cập](https://docs.ego-exo4d-data.org/getting-started/). Mỗi người dùng phải tự xin quyền.
- Thỏa thuận cấm cung cấp dữ liệu cho bên thứ ba, kể cả một phần. Không công bố video, metadata nguồn, checksum, inventory hay báo cáo kiểm tra.
- Theo thỏa thuận, hình ảnh và video chỉ được xuất hiện trong công bố nghiên cứu, học thuật hoặc website của công bố đó. Riêng repo này được Lab22 cho phép thêm một số việc, nêu ở bảng dưới.
- Chỉ được sao chép hoặc sửa dữ liệu trong phạm vi mục đích được cấp phép. Vi phạm làm giấy phép tự chấm dứt và phải xóa mọi bản dữ liệu.
- Công bố dựa trên dataset phải trích dẫn: Ego-Exo4D: Understanding Skilled Human Activity from First- and Third-Person Perspectives. https://arxiv.org/abs/2311.18259

Lab22 trả lời qua email (nhận ngày 2026-12-16) cho riêng repo này, và cho biết không cần xin phép từng trường đại học:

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

Mọi video khác trong `data/raw/` không thuộc tập con, gồm `cam04` và các bản trong `downscaled/`.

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

   [Tập đối chứng](../README.md) được tạo từ bản 448px, nằm ở phần tải riêng:

   ```
   uvx lab22@0.1.4 download egoexo4d -o data/raw/egoexo4d --parts downscaled_takes/448 --uids cmu_bike02_4 cmu_bike08_5 georgiatech_covid_14_7 --views exo
   ```

3. Lập `data/inventory.csv`. Lệnh đối chiếu MD5 từng video với manifest nguồn và không ghi gì nếu có file thiếu hoặc sai:

   ```
   uv run python -m src.inventory build --config configs/subset.yaml
   ```

4. Kiểm tra đầu vào và ghi `outputs/inventory_report.json`:

   ```
   uv run python -m src.inventory check
   ```

5. Tải timesync để `temporal build` báo lệch [thời điểm ghi](../GLOSSARY.md). Bỏ qua bước này thì lệnh vẫn chạy, để trống `capture_delta_s`:

   ```
   uvx lab22@0.1.4 download egoexo4d -o data/raw/egoexo4d --parts captures --no-metadata --uids cmu_bike02_4 cmu_bike08_5 georgiatech_covid_14_7
   ```

   Lần tải này kèm `post_surveys.csv` (khảo sát người tham gia); pipeline không đọc file đó. Số liệu timesync là dữ liệu nguồn: chỉ giữ trên máy, không đưa vào repo, issue hay PR.

## Inventory và báo cáo

`inventory.csv` có một dòng cho mỗi mẫu: `take_id`, `camera_id`, `uri` (tính từ gốc repo), `sha256`.

Báo cáo ghi số mẫu hợp lệ, số mẫu lỗi và các take còn dưới hai camera hợp lệ. Lệnh trả exit code 1 nếu có mẫu lỗi hoặc take như vậy. Mỗi mẫu lỗi có một nguyên nhân:

| `reason` | Ý nghĩa |
|---|---|
| `missing_file` | Không có file tại `uri` |
| `checksum_mismatch` | SHA-256 khác inventory |
| `unreadable` | FFprobe không đọc được hoặc PyAV không giải mã được frame đầu |

## Quy ước thư mục

- `data/raw/`: dữ liệu gốc, không sửa.
- `data/faults/`: bản sao video đã chèn lỗi.
- `data/fault_labels/`: nhãn của các lỗi đó. QA không được đọc thư mục này.

Hai thư mục lỗi được tạo khi milestone M02 và M03 cần; M02 tạo chúng bằng `uv run python -m src.faults build`.
