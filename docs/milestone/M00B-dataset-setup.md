# M00B: Dataset Setup (Ego-Exo4D)

[Spec](../spec.md)

## Mục tiêu

Chuẩn bị tập dữ liệu nhỏ có thể tái tạo để bắt đầu M01.

## Kiến thức cần đạt

- Data Provenance & Access Rights
- Multi-camera Inventory & Checksums

## Định hướng triển khai

1. Theo hướng dẫn truy cập ở mục 3 của spec, tải metadata và video gốc 4K cho 3 take, mỗi take 3 camera. Nếu chưa có quyền, dùng hai luồng tự quay hoặc mô phỏng cùng sự kiện.
2. Giữ nguyên file gốc. Lập `inventory.csv` gồm `take_id`, `camera_id`, `uri`, `sha256` từ metadata nguồn; inventory chỉ giữ trên máy, không commit. Lưu bản tạo lỗi và nhãn lỗi ở thư mục riêng.
3. Ghi nguồn, phiên bản, quyền sử dụng và cách tạo lại tập con trong `data/README.md`. Cấu hình smoke test dùng hai video của tập con này.

## Kết quả mong đợi

- `inventory.csv` và báo cáo kiểm tra đầu vào ghi số mẫu hợp lệ, mẫu lỗi và nguyên nhân.

## Kiểm chứng đầu ra

- [x] Mỗi cặp take và camera là duy nhất.
- [x] Mỗi take có ít nhất hai góc nhìn đọc được.
- [x] Thử bỏ một đường dẫn trên bản sao inventory và kiểm tra báo cáo chỉ đúng camera thiếu.
