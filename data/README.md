# Dữ liệu

Trong thư mục này, Git chỉ theo dõi file README. Video, metadata nguồn và inventory nằm trên máy.

## Nguồn và quyền sử dụng

- Nguồn: [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/), phiên bản v2, video gốc 3840×2160.
- Phải ký thỏa thuận cấp phép trước khi tải; xem [hướng dẫn truy cập](https://docs.ego-exo4d-data.org/getting-started/). Thỏa thuận có giới hạn về phân phối lại.
- Không công bố video, metadata nguồn, inventory hay báo cáo kiểm tra.

## Tập con

Lựa chọn nằm trong [`configs/subset.yaml`](../configs/subset.yaml): 3 take, mỗi take 3 camera exo, tổng cộng 9 mẫu (khoảng 485 MB).

| Take | Camera | Thời lượng |
|---|---|---|
| `cmu_bike02_4` | `cam01`, `cam02`, `cam03` | 3,7 s |
| `cmu_bike08_5` | `cam01`, `cam02`, `cam03` | 16,0 s |
| `georgiatech_covid_14_7` | `cam01`, `cam02`, `cam03` | 34,6 s |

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

3. Lập `data/inventory.csv`. Lệnh đối chiếu MD5 từng video với manifest nguồn và không ghi gì nếu có file thiếu hoặc sai:

   ```
   uv run python -m src.inventory build --config configs/subset.yaml
   ```

4. Kiểm tra đầu vào và ghi `outputs/inventory_report.json`:

   ```
   uv run python -m src.inventory check
   ```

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

Hai thư mục lỗi được tạo khi milestone M02 và M03 cần.
