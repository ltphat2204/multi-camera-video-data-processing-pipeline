# Spec: Multi-Camera Video Data Processing Pipeline (P01)

Chi tiết của từng milestone được xác định khi bắt đầu milestone đó.

## 1. Bài toán

Dữ liệu nhiều camera không thể đưa thẳng vào mô hình nếu định dạng, dấu thời gian và chất lượng chưa được kiểm chứng. Project xây dựng pipeline thu nhận, giải mã, kiểm tra và đóng gói dữ liệu video nhiều góc nhìn, để những project tiếp theo sử dụng cùng một hợp đồng dữ liệu.

- **Input:** MP4 nhiều camera, metadata take/camera, dữ liệu thời gian và cảm biến nếu có.
- **Output:** manifest có phiên bản, bảng metadata và QA theo take/camera/interval, đường dẫn video gốc hoặc video đã xử lý, báo cáo kiểm chứng.

## 2. Phạm vi

- **Trong phạm vi:** xử lý offline, local-first, có thể chạy lại.
- **Ngoài phạm vi:** thiết kế hệ thống streaming real-time, hiệu chuẩn lại rig, phát triển thuật toán 3D.

## 3. Dataset

### 3.1 Chính: Ego-Exo4D

- Nguồn: [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/), gồm video frame-aligned nhiều góc nhìn và metadata. Tái sử dụng các take từ project CV thứ hai nếu đã có quyền truy cập.
- [Downscaled Takes](https://docs.ego-exo4d-data.org/data/downscaled_takes/) (448px cạnh ngắn) giúp giảm tài nguyên; [Metadata](https://docs.ego-exo4d-data.org/data/metadata/) mô tả thông tin nguồn.
- Chọn trước 2–3 take, 2–3 camera/take để smoke test. Tăng đến 10–20 take nếu dung lượng và quyền truy cập cho phép. Không tải toàn bộ.
- Kiểm tra [hướng dẫn truy cập/tải dữ liệu](https://docs.ego-exo4d-data.org/getting-started/) và điều khoản hiện hành.

### 3.2 Đối chứng: video mô phỏng lỗi

- Tạo bản sao từ tập con được phép hoặc video tự quay (có sự đồng ý của người xuất hiện).
- Chèn blur, exposure, che khuất, mất khung, thiếu camera, offset và clock drift biết trước.
- Lưu ground truth riêng, không để QA đọc nhãn lỗi làm đầu vào.
- Vì Ego-Exo4D đã được đồng bộ, chỉ có thể kiểm chứng phát hiện lỗi nhân tạo và tính nhất quán; không suy rộng sang khả năng đồng bộ phần cứng thực tế.

### 3.3 Phương án khi chưa truy cập được

Video tự quay đồng thời bằng hai thiết bị, hoặc hai luồng mô phỏng có cùng nội dung và timestamp tham chiếu. Chỉ thay dataset, giữ nguyên giao diện pipeline.

## 4. Định hướng triển khai

```
raw recordings → inventory → decode/timestamp → temporal QA → visual QA → versioned manifest → release
```

- **Video inspection & decoding:** FFprobe, FFmpeg, PyAV.
- **Quality assessment:** OpenCV.
- **Storage & packaging:** PyArrow, Parquet; S3-compatible storage nếu có điều kiện.
- **Execution:** module + CLI/pipeline runner; input/output contract và validation riêng cho từng stage. Ưu tiên xử lý theo luồng thay vì lưu toàn bộ frame.

## 5. Milestones

| Mã | Nội dung | Thời gian |
|---|---|---|
| [M00A](milestone/M00A-project-setup.md) | Project Setup | |
| [M00B](milestone/M00B-dataset-setup.md) | Dataset Setup (Ego-Exo4D) | |
| [M01](milestone/M01-video-inspection-decoding.md) | Video Inspection & Decoding | Tuần 1 |
| [M02](milestone/M02-temporal-integrity.md) | Multi-Camera Ingestion & Temporal Integrity | Tuần 1 |
| [M03](milestone/M03-visual-quality.md) | Visual Quality Assessment | Tuần 2 |
| [M04](milestone/M04-storage-packaging.md) | Dataset Storage & Packaging | Tuần 3 |
| [M05](milestone/M05-integrated-pipeline.md) | Integrated Pipeline & Benchmark | Tuần 3 |

Hoàn thành core trong khoảng 3 tuần (45–60 giờ, ước lượng). Điều chỉnh theo dữ liệu và thời gian thực tế.

## 6. Kết quả mong đợi

- Dataset nhiều camera có cấu trúc, phiên bản, manifest, QA report và provenance.
- Benchmark các phương pháp giải mã và lưu metadata; báo cáo độ chính xác phát hiện lỗi trên tập đối chứng.
- Demo kiểm tra một take và trực quan hóa các khoảng lỗi; không công bố video hạn chế quyền.

## 7. Tài liệu kỹ thuật

[FFmpeg/FFprobe](https://ffmpeg.org/ffprobe.html) · [PyAV](https://pyav.org/docs/stable/) · [PyArrow](https://arrow.apache.org/docs/python/) · [Ego-Exo4D](https://docs.ego-exo4d-data.org/)
