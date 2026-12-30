# Multi-Camera Video Data Processing Pipeline

Pipeline offline thu nhận, giải mã, kiểm tra và đóng gói video nhiều góc nhìn thành dataset có phiên bản, sẵn sàng cho các project machine learning phía sau.

## Vấn đề

Dữ liệu nhiều camera không thể đưa thẳng vào mô hình nếu định dạng, dấu thời gian và chất lượng chưa được kiểm chứng. Project này kiểm tra cả ba, rồi bàn giao dữ liệu qua một hợp đồng chung để các project tiếp theo không phải phụ thuộc vào mã nội bộ của pipeline.

## Pipeline

```mermaid
flowchart LR
    A[Raw recordings] --> B[Inventory]
    B --> C[Decode / thời điểm trình chiếu]
    C --> D[Temporal QA]
    D --> E[Visual QA]
    E --> F[Release manifest]
    F --> G[Release]
```

- **Input:** MP4 nhiều camera, metadata take/camera, dữ liệu thời gian và cảm biến nếu có.
- **Output:** Manifest phát hành, bảng metadata và QA theo take/camera/interval, đường dẫn video, báo cáo kiểm chứng.

## Trọng tâm kỹ thuật

- **Thời gian của video:** đọc PTS và time base, không coi số thứ tự frame là thời điểm ghi.
- **Tính toàn vẹn thời gian:** ghép quan sát giữa các camera theo thời điểm trình chiếu; phát hiện frame gap, frame trùng, camera thiếu, offset và drift.
- **Chất lượng hình ảnh:** chấm điểm blur và exposure, đánh giá che khuất khi cần, tổng hợp lỗi thành khoảng thời gian.
- **Đóng gói dữ liệu:** Parquet, Manifest phát hành, checksum và provenance.
- **Khả năng chạy lại:** xử lý theo luồng, chạy từ cấu hình, đối chiếu kết quả giữa các lần chạy.

## Công nghệ

Python · FFmpeg/FFprobe · PyAV · OpenCV · PyArrow/Parquet

## Dữ liệu

Nguồn chính là một tập con nhỏ của [Ego-Exo4D](https://docs.ego-exo4d-data.org/overview/). Repo không chứa dữ liệu và không công bố video hạn chế quyền.

Trích dẫn: Ego-Exo4D: Understanding Skilled Human Activity from First- and Third-Person Perspectives. https://arxiv.org/abs/2311.18259

## Cài đặt

Yêu cầu: [uv](https://docs.astral.sh/uv/) và [FFmpeg](https://ffmpeg.org/download.html) 8.1, có `ffmpeg` và `ffprobe` trong PATH.

```
uv sync --locked
```

Tải dữ liệu, lập inventory và kiểm tra đầu vào theo [`data/README.md`](data/README.md).

## Sử dụng

Chạy từ gốc repo. Kết quả ghi vào `outputs/`; thêm `--help` để xem các tùy chọn.

Kiểm tra công cụ, thư viện và giải mã frame đầu của hai video trong [`configs/smoke.yaml`](configs/smoke.yaml):

```
uv run python -m src.smoke --config configs/smoke.yaml
```

[Chạy cả pipeline](docs/technicals/pipeline.md), từ inventory đến bản phát hành đã kiểm tra, sau khi đã commit mã và cấu hình:

```
uv run python -m src.pipeline run 1.0.0 --config configs/pipeline.yaml
```

Lệnh trả exit 0 khi bản phát hành đã tạo và qua kiểm tra, kể cả khi có mẫu lỗi; exit 1 khi bị từ chối hoặc phải dừng. Báo cáo của lần chạy nằm ở `outputs/pipeline_report.json`. Các lệnh xử lý và đóng gói dưới đây chạy riêng từng bước.

[Đối chiếu](docs/technicals/pipeline.md#chạy-lại-và-đối-chiếu) bản phát hành của hai lần chạy; exit 0 khi kết quả giống nhau, exit 1 khi khác hoặc có thư mục không hợp lệ:

```
uv run python -m src.pipeline compare outputs/releases/1.0.0 outputs/again/releases/1.0.0
```

Xử lý dữ liệu, theo thứ tự:

```
uv run python -m src.frames build      # giải mã, ghi Manifest frame và contact sheet
uv run python -m src.frames check      # đối chiếu kết quả với FFprobe
uv run python -m src.temporal build    # ghép camera và QA thời gian
uv run python -m src.visual build      # chấm phơi sáng, độ nét, che khuất; kết luận hình ảnh từng camera
```

Lệnh trả exit 1 khi có mẫu lỗi, sai lệch hoặc phát hiện mức `error`.

Đóng gói các kết quả trên thành một [bản phát hành](docs/technicals/release.md) có phiên bản, sau khi đã commit mã và cấu hình:

```
uv run python -m src.release build 1.0.0
```

Bản phát hành nằm trong `outputs/releases/1.0.0/`. Mẫu có file bị mất hoặc sai checksum bị [loại khỏi bản phát hành](docs/technicals/release.md#mẫu-bị-loại) và được ghi vào Manifest phát hành; mẫu lỗi khác vẫn nằm trong đó kèm Kết luận QA. Lệnh trả exit 0 trong cả hai trường hợp, và exit 1 khi từ chối đóng gói. Bản phát hành chứa checksum và số đo của dataset: chỉ giữ trên máy.

[Kiểm tra](docs/technicals/release.md#kiểm-tra) một bản phát hành còn nguyên vẹn hay không; lệnh in mọi sai lệch và trả exit 1 khi có:

```
uv run python -m src.release check 1.0.0
```

[Thử bản phát hành qua S3](docs/technicals/s3.md) với một server chạy trên máy; lệnh đọc lại, so checksum rồi xóa bucket tạm:

```
uv run python -m src.release upload 1.0.0 --endpoint 127.0.0.1:8333
```

Contact sheet chứa hình ảnh từ dataset: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR. Xem [quyền sử dụng](data/README.md#nguồn-và-quyền-sử-dụng).

Đo tốc độ giải mã (chỉ trên Windows):

```
uv run python -m src.frames benchmark
```

[So sánh CSV và Parquet](docs/technicals/storage_benchmark.md) trên một bản phát hành, ghi `outputs/storage_benchmark.json`:

```
uv run python -m src.release benchmark 1.0.0
```

Đánh giá QA trên tập đối chứng có lỗi biết trước (`temporal evaluate`, `visual evaluate`) gồm nhiều bước phải làm đúng thứ tự: xem [hướng dẫn đánh giá](docs/technicals/evaluation.md).

Chạy test (không cần dữ liệu Ego-Exo4D):

```
uv run pytest
```

## Tài liệu

- [Giải mã và Manifest frame](docs/technicals/frames.md): file kết quả, mã lỗi, contact sheet, benchmark.
- [QA thời gian](docs/technicals/temporal.md): quy tắc ghép camera, loại phát hiện, timesync, đứng hình, giới hạn.
- [QA hình ảnh](docs/technicals/visual.md): điểm từng frame, phát hiện phơi sáng, mờ và che khuất, kết luận từng camera, contact sheet của phát hiện.
- [Pipeline](docs/technicals/pipeline.md): cấu hình, điều kiện chạy, khi nào dừng, đối chiếu hai lần chạy, báo cáo của lần chạy.
- [Bản phát hành](docs/technicals/release.md): cấu trúc, điều kiện đóng gói, kiểm tra, quy tắc tăng phiên bản, giới hạn.
- [Hợp đồng bàn giao](docs/technicals/handoff.md): các trường mà project khác cần, QA status, thời gian, chương trình đọc mẫu.
- [Thử bản phát hành qua S3](docs/technicals/s3.md): chạy server trên máy, các bước kiểm tra, giới hạn.
- [So sánh CSV và Parquet](docs/technicals/storage_benchmark.md): cách đo, cách đọc kết quả, giới hạn.
- [Tập đối chứng và đánh giá](docs/technicals/evaluation.md): cách tạo lỗi, nhãn, quy trình chọn ngưỡng.
- [Dữ liệu](data/README.md), [đặc tả](docs/spec.md), [thuật ngữ](GLOSSARY.md).

## Lộ trình

- [x] [M00A: Project Setup](docs/milestone/M00A-project-setup.md)
- [x] [M00B: Dataset Setup](docs/milestone/M00B-dataset-setup.md)
- [x] [M01: Video Inspection & Decoding](docs/milestone/M01-video-inspection-decoding.md)
- [x] [M02: Multi-Camera Ingestion & Temporal Integrity](docs/milestone/M02-temporal-integrity.md)
- [x] [M03: Visual Quality Assessment](docs/milestone/M03-visual-quality.md)
- [x] [M04: Dataset Storage & Packaging](docs/milestone/M04-storage-packaging.md)
- [x] [M05: Integrated Pipeline & Benchmark](docs/milestone/M05-integrated-pipeline.md)
