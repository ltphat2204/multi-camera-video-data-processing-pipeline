# M02: Multi-Camera Ingestion & Temporal Integrity

[Spec](../spec.md)

> Lab22 đã xác nhận (2026-12-16): được tạo bản sao cục bộ của video Ego-Exo4D rồi chèn lỗi để thử nghiệm. Không phân phối các bản sao này; xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).

## Mục tiêu

Chuẩn hóa các luồng camera thành tập quan sát có quan hệ thời gian rõ ràng và phát hiện dữ liệu thiếu.

## Kiến thức cần đạt

- Time Base & Clock Domain
- Timestamp Join & Matching Tolerance
- Temporal Offset & Clock Drift
- Frame Gaps, Duplicate Frames & Missing Streams
- Multi-rate Sensor / IMU Data (nếu có)

## Định hướng triển khai

1. Lập inventory theo take/camera từ kết quả M01.
2. Chuẩn hóa đơn vị timestamp; giữ timestamp nguồn và timestamp chuẩn hóa.
3. Kiểm tra coverage, duplicate, frame gap và camera thiếu.
4. Ghép quan sát theo timestamp gần nhất trong tolerance có căn cứ.
5. Tạo tập đối chứng với offset, drift và dropped frames biết trước; giữ nhãn lỗi riêng.
6. Chỉ đánh giá sync drift vật lý khi có mốc thời gian tham chiếu chung; nếu không, báo giới hạn.

## Kết quả mong đợi

- Alignment table theo take/camera/timestamp.
- Temporal QA report: missing streams, frame coverage, unmatched frames, sai lệch theo thời gian.

## Kiểm chứng đầu ra

- [x] Đo precision/recall phát hiện lỗi trên tập đối chứng.
- [x] Đo sai số offset/drift nếu có tham chiếu.
- [x] Đối chiếu số frame hợp lệ và tỷ lệ có đối ứng.
- [x] Bảo toàn dữ liệu thô.
