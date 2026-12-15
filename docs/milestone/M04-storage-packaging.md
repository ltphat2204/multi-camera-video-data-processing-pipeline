# M04: Dataset Storage & Packaging

[Spec](../spec.md)

## Mục tiêu

Biến metadata và kết quả QA thành dataset dễ truy vấn và tái sử dụng.

## Kiến thức cần đạt

- Dataset Schema & Metadata
- Row-oriented vs. Column-oriented Storage
- Apache Arrow & Parquet
- Partitioning & Compression
- Manifest, Provenance & Checksum
- Dataset Versioning
- S3-compatible Object Storage

## Định hướng triển khai

1. Tách bảng recordings, frame/interval metadata và QA events; lưu video MP4 theo URI.
2. Lưu metadata bằng Parquet; so sánh với CSV trên cùng dữ liệu, thử đọc chọn cột và lọc partition.
3. Tạo release manifest gồm nguồn dữ liệu, schema version, config hash và checksum.
4. Thử upload/list/read với S3-compatible bucket hoặc local emulator nếu có điều kiện; ghi rõ môi trường.
5. Chỉ bổ sung HDF5/MCAP nếu cần lưu tensor hoặc bản ghi cảm biến tương ứng.

## Kết quả mong đợi

- Dataset release mẫu; Parquet tables, manifest có phiên bản, data dictionary, checksum, provenance.

## Kiểm chứng đầu ra

- [ ] Kiểm tra schema, ID, URI và checksum.
- [ ] Truy vấn theo take, camera, QA status.
- [ ] Đo dung lượng và thời gian đọc.
- [ ] Phân biệt kết quả local emulator với cloud thật.
