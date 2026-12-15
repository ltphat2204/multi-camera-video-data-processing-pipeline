# M01: Video Inspection & Decoding

[Spec](../spec.md)

## Mục tiêu

Đọc được một video và hiểu cách thời gian của video được biểu diễn, không giả định số thứ tự frame đồng nghĩa thời điểm ghi.

## Kiến thức cần đạt

- Video Container & Codec
- Inter-frame Compression & GOP
- Constant / Variable Frame Rate (CFR / VFR)
- Time Base, PTS & DTS
- Presentation Time vs. Sensor Capture Time
- Pixel Format
- FFprobe, FFmpeg, PyAV

## Định hướng triển khai

1. Tạo inventory từ video và metadata nguồn.
2. Dùng FFprobe để khảo sát container, stream và thông số video.
3. Triển khai decoder PyAV: đọc frame theo luồng, lấy PTS/time base và chuyển đổi timestamp.
4. So sánh khả năng giải mã của PyAV và OpenCV trên cùng video, cùng phạm vi giải mã.
5. Xuất frame preview/contact sheet kèm timestamp; ghi nhận file thiếu hoặc hỏng.

## Kết quả mong đợi

- Video inspection module và decoder module.
- Stream metadata; manifest gồm `take_id`, `camera_id`, `uri`, `stream_id`, `frame_index`, `pts`, `time_base`, `timestamp_s`.
- Frame preview và báo cáo lỗi.

## Kiểm chứng đầu ra

- [ ] Đối chiếu metadata, duration và timestamp theo thứ tự trình chiếu với FFprobe.
- [ ] Xử lý trường hợp thiếu PTS.
- [ ] Đo thời gian giải mã và peak RAM.
- [ ] Kiểm chứng artifact bằng script.
