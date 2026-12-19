# M03: Visual Quality Assessment

[Spec](../spec.md)

## Mục tiêu

Biến lỗi thị giác thành tín hiệu QA có thể kiểm tra tự động.

## Kiến thức cần đạt

- Image Sharpness: Variance of Laplacian / Image Gradient
- Exposure Assessment: Intensity Histogram
- Occlusion & Visibility Assessment
- Temporal Quality Aggregation
- Threshold Calibration
- Precision, Recall, F1 & False Positives

## Định hướng triển khai

1. Triển khai baseline blur và exposure scoring.
2. Đánh giá occlusion/visibility bằng detector phù hợp nếu cần; không đồng nhất confidence thấp với che khuất.
3. Tạo clip lỗi có nhãn; lấy mẫu clip thật để khảo sát false alarm.
4. Chọn ngưỡng trên tập phát triển, khóa ngưỡng trước khi đánh giá.
5. Tổng hợp score và QA flags thành khoảng thời gian theo take/camera.

## Kết quả mong đợi

- Visual QA module; QA events gồm reason code, score, interval, pass/review/fail.
- Contact sheet và báo cáo QA theo take.

## Kiểm chứng đầu ra

- [x] Đo precision, recall, F1 theo loại lỗi trên tập kiểm chứng.
- [x] Phân tích cảnh tối hợp lệ, bề mặt ít texture, chuyển động nhanh và các false alarm.
