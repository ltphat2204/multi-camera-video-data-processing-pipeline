# Inventory và báo cáo

`inventory.csv` có một dòng cho mỗi mẫu: `take_id`, `camera_id`, `uri` (tính từ gốc repo), `sha256`.

Báo cáo ghi số mẫu hợp lệ, số mẫu lỗi và các take còn dưới hai camera hợp lệ. Lệnh trả exit code 1 nếu có mẫu lỗi hoặc take như vậy. Mỗi mẫu lỗi có một nguyên nhân:

| `reason` | Ý nghĩa |
|---|---|
| `missing_file` | Không có file tại `uri` |
| `checksum_mismatch` | SHA-256 khác inventory |
| `unreadable` | FFprobe không đọc được hoặc PyAV không giải mã được frame đầu |
