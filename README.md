# Multi-Camera Video Data Processing Pipeline

Pipeline offline thu nhận, giải mã, kiểm tra và đóng gói video nhiều góc nhìn thành dataset có phiên bản, sẵn sàng cho các project machine learning phía sau.

## Vấn đề

Dữ liệu nhiều camera không thể đưa thẳng vào mô hình nếu định dạng, dấu thời gian và chất lượng chưa được kiểm chứng. Project này kiểm tra cả ba, rồi bàn giao dữ liệu qua một hợp đồng chung để các project tiếp theo không phải phụ thuộc vào mã nội bộ của pipeline.

## Pipeline

```mermaid
flowchart LR
    A[Raw recordings] --> B[Inventory]
    B --> C[Decode / timestamp]
    C --> D[Temporal QA]
    D --> E[Visual QA]
    E --> F[Versioned manifest]
    F --> G[Release]
```

- **Input:** MP4 nhiều camera, metadata take/camera, dữ liệu thời gian và cảm biến nếu có.
- **Output:** manifest có phiên bản, bảng metadata và QA theo take/camera/interval, đường dẫn video, báo cáo kiểm chứng.

## Trọng tâm kỹ thuật

- **Thời gian của video:** đọc PTS và time base, không coi số thứ tự frame là thời điểm ghi.
- **Tính toàn vẹn thời gian:** ghép quan sát giữa các camera theo timestamp; phát hiện frame gap, frame trùng, camera thiếu, offset và drift.
- **Chất lượng hình ảnh:** chấm điểm blur và exposure, đánh giá che khuất khi cần, tổng hợp lỗi thành khoảng thời gian.
- **Đóng gói dữ liệu:** Parquet, manifest có phiên bản, checksum và provenance.
- **Khả năng chạy lại:** xử lý theo luồng, chạy từ cấu hình, đối chiếu kết quả giữa các lần chạy.

## Công nghệ

Python · FFmpeg/FFprobe · PyAV · OpenCV · PyArrow/Parquet

## Dữ liệu

Nguồn chính là một tập con nhỏ của [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/). Repo không chứa dữ liệu và không công bố video hạn chế quyền.

## Cài đặt

Yêu cầu: [uv](https://docs.astral.sh/uv/) và [FFmpeg](https://ffmpeg.org/download.html) 8.1, có `ffmpeg` và `ffprobe` trong PATH.

```
uv sync --locked
```

Đặt hai video `cam01.mp4` và `cam03.mp4` của take `cmu_bike02_4` vào `data/raw/egoexo4d/takes/cmu_bike02_4/frame_aligned_videos/`. Danh sách video nằm trong [`configs/smoke.yaml`](configs/smoke.yaml), đường dẫn tính từ gốc repo.

Kiểm tra công cụ, thư viện và giải mã frame đầu của từng video:

```
uv run python -m src.smoke --config configs/smoke.yaml
```

Chạy test (không cần dữ liệu Ego-Exo4D):

```
uv run pytest
```

## Lộ trình

- [x] [M00A: Project Setup](docs/milestone/M00A-project-setup.md)
- [ ] [M00B: Dataset Setup](docs/milestone/M00B-dataset-setup.md)
- [ ] [M01: Video Inspection & Decoding](docs/milestone/M01-video-inspection-decoding.md)
- [ ] [M02: Multi-Camera Ingestion & Temporal Integrity](docs/milestone/M02-temporal-integrity.md)
- [ ] [M03: Visual Quality Assessment](docs/milestone/M03-visual-quality.md)
- [ ] [M04: Dataset Storage & Packaging](docs/milestone/M04-storage-packaging.md)
- [ ] [M05: Integrated Pipeline & Benchmark](docs/milestone/M05-integrated-pipeline.md)
