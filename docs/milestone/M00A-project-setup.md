# M00A: Project Setup

[Spec](../spec.md)

## Mục tiêu

Dựng lại được môi trường và chạy thử trước khi tải dữ liệu.

## Kiến thức cần đạt

- Python Virtual Environments & Dependency Locking
- CLI Configuration & Smoke Testing

## Định hướng triển khai

1. Khởi tạo Git với `src/`, `tests/`, `configs/` và `outputs/`. Loại dữ liệu, weights, secrets và output khỏi Git bằng `.gitignore`.
2. Tạo môi trường Python riêng, cài FFmpeg, FFprobe, PyAV, OpenCV và PyArrow. Ghi phiên bản Python, khóa dependency và tạo `configs/smoke.yaml` dùng đường dẫn tương đối.
3. Viết lệnh `python -m src.smoke --config configs/smoke.yaml`. Dùng FFprobe đọc thông số và PyAV giải mã frame đầu. Bộ test tự tạo video thử 2 giây bằng FFmpeg; lệnh smoke không tạo video.

## Kết quả mong đợi

- Repo có README hướng dẫn cài đặt, file khóa phiên bản, cấu hình mẫu và lệnh chạy thử.

## Kiểm chứng đầu ra

- [x] Cài lại từ môi trường sạch theo README.
- [x] Đối chiếu kích thước frame với FFprobe.
- [x] Khi thiếu FFmpeg, lệnh báo rõ công cụ cần cài.
