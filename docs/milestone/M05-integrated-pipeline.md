# M05: Integrated Pipeline & Benchmark

[Spec](../spec.md)

## Mục tiêu

Hoàn thiện pipeline local có thể chạy lại, tạo sản phẩm độc lập và hợp đồng bàn giao cho P02.

## Kiến thức cần đạt

- Streaming Decode Performance
- Data Error Handling & Validation
- Reproducible Benchmark
- End-to-end Pipeline Execution
- Dataset Handoff Contract

## Định hướng triển khai

1. Tích hợp M01–M04 thành pipeline từ raw manifest đến dataset release.
2. Chạy tập nhỏ, sau đó tăng quy mô; thử video hỏng, camera thiếu, lỗi timestamp và ảnh kém chất lượng.
3. Tách file bị lỗi khỏi release, ghi lý do; chạy lại cùng cấu hình để đối chiếu ID và kết quả.
4. Đo wall-clock, frames/s hoặc video-hours/hour, peak RAM và dung lượng.
5. Bàn giao manifest cho loader của P02 qua hợp đồng dữ liệu, không phụ thuộc mã nội bộ.

## Kết quả mong đợi

- Repository module hóa, CLI/config, pipeline runner, test dữ liệu, artifact từng stage, QA report, dataset release và README.
- Manifest: `take_id`, `camera_id`, URI, timestamp policy, QA status, `dataset_version`.

## Kiểm chứng đầu ra

- [ ] Chạy pipeline end-to-end từ cấu hình.
- [ ] Kiểm chứng tính đầy đủ, xử lý lỗi và khả năng tái lập.
- [ ] P02 đọc được manifest mà không phải sửa mã nội bộ P01.
