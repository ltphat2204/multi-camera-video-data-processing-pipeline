# Pipeline

Chạy mọi bước từ [inventory](inventory.md) đến một [bản phát hành](release.md) đã kiểm tra. Chạy từ gốc repo, sau khi đã commit mã và cấu hình:

```
uv run python -m src.pipeline run 1.0.0 --config configs/pipeline.yaml
```

Thứ tự: [`frames build`](frames.md), [`temporal build`](temporal.md), [`visual build`](visual.md), [`release build`](release.md), [`release check`](release.md#kiểm-tra). Mọi bước luôn được chạy lại, không dùng kết quả của lần chạy trước. Mỗi bước chạy trong một tiến trình riêng.

Pipeline không lập inventory: lập lại mỗi lần chạy sẽ che mất file bị thiếu. Xem [cách lập](../../data/README.md#tạo-lại).

## Cấu hình

[`configs/pipeline.yaml`](../../configs/pipeline.yaml) dành cho 9 mẫu của tập con hiện có. Hai cấu hình khác, mỗi cấu hình có inventory và thư mục kết quả riêng:

- [`configs/pipeline_24.yaml`](../../configs/pipeline_24.yaml): [tập 24 mẫu](../../data/README.md#tập-24-mẫu).
- [`configs/pipeline_faults.yaml`](../../configs/pipeline_faults.yaml): [tập lỗi](../../data/README.md#tập-lỗi-của-pipeline).

Đường dẫn tính từ thư mục chạy lệnh.

| Khóa | Ý nghĩa |
| --- | --- |
| `inventory` | File inventory |
| `output_dir` | Thư mục kết quả của mọi bước; bản phát hành nằm trong `releases/` của thư mục này |
| `subset` | Không bắt buộc. Cấu hình tập con; inventory phải gồm đúng các mẫu của nó |

`--output-dir` thay cho `output_dir`, để chạy lại cùng cấu hình mà không ghi đè lần chạy trước. Giữ thư mục này trong `outputs/` để Git không theo dõi. Ngưỡng QA lấy từ `configs/temporal.yaml` và `configs/visual.yaml`.

## Khi bị từ chối

Lệnh in lý do và trả exit 1 trước khi giải mã, không ghi báo cáo, khi:

- Phiên bản sai dạng hoặc đã có trong thư mục kết quả.
- `src/`, `configs/` hoặc một cấu hình được dùng có thay đổi chưa commit hay không được Git theo dõi.
- Thiếu FFmpeg hoặc FFprobe.
- Cấu hình hoặc inventory sai, kể cả `uri` không phải đường dẫn tương đối.
- Các mẫu trong inventory khác tập con đã khai báo.

## Khi có mẫu lỗi và khi dừng

Mẫu lỗi không làm pipeline dừng: ba bước đầu trả exit 1 nhưng vẫn ghi đủ kết quả, nên pipeline chạy tiếp. Mẫu có file bị mất hoặc sai checksum bị [loại khỏi bản phát hành](release.md#mẫu-bị-loại); mẫu lỗi khác vẫn nằm trong đó kèm Kết luận QA.

Pipeline dừng ngay và trả exit 1 khi một bước kết thúc bằng thông báo lỗi hoặc exception, bị tắt, hoặc khi bước đóng gói hay kiểm tra không đạt. Pipeline cũng dừng như vậy khi chính nó gặp lỗi giữa hai bước, không ghi được báo cáo, hoặc bị ngắt bằng Ctrl+C. Khi đó không có bản phát hành, kể cả khi thư mục kết quả còn đủ kết quả của lần chạy trước: bản phát hành mà lần chạy này đã tạo bị xóa. Không xóa được thì lý do dừng nêu rõ thư mục còn lại. Bản phát hành do lệnh khác tạo trước khi bước đóng gói bắt đầu thì được giữ. Commit đổi giữa chừng thì `release build` từ chối đóng gói.

Lý do dừng được in ra stderr và ghi vào báo cáo. Không ghi được báo cáo thì stderr nói rõ, và báo cáo trên đĩa có thể thiếu hoặc cũ.

Exit 0 nghĩa là bản phát hành đã tạo và qua kiểm tra. Bản phát hành do `pipeline run` tạo chỉ được giữ khi exit 0. Ngoại lệ: tiến trình điều phối bị tắt đột ngột (ví dụ bằng Task Manager) thì không kịp xóa, và báo cáo vẫn là `running`.

## Chạy lại và đối chiếu

Chạy lại cùng cấu hình, ghi vào thư mục khác, rồi đối chiếu hai bản phát hành:

```
uv run python -m src.pipeline run 1.0.0 --config configs/pipeline.yaml --output-dir outputs/again
uv run python -m src.pipeline compare outputs/releases/1.0.0 outputs/again/releases/1.0.0
```

`compare` nhận hai thư mục bản phát hành, gọi là A và B theo thứ tự. Lệnh chỉ đọc, không cần inventory, Git hay video.

| Nội dung | Ảnh hưởng exit code |
| --- | --- |
| Danh sách mẫu; `event_id` kèm mẫu, bước và loại của từng phát hiện; mẫu bị loại và lý do; SHA-256 của từng bảng | Có: khác thì exit 1 |
| Phiên bản, nguồn, commit, cấu hình, đầu vào (`inputs`), công cụ trong Manifest phát hành | Không: chỉ in ra khi khác |
| Thời điểm tạo, data dictionary | Không so |

Mỗi điểm khác là một dòng. Kết quả giống nhau thì exit 0. Bản phát hành cũ không có trường `excluded` được coi là không có mẫu bị loại.

Trước khi so, lệnh kiểm tra từng bản phát hành như [`release check`](release.md#kiểm-tra), trừ video và việc `dataset_version` khớp phiên bản được yêu cầu. Thư mục không hợp lệ, kể cả khi bảng không khớp SHA-256 trong Manifest phát hành của chính nó, thì lệnh dừng với thông báo và exit 1.

Parquet chỉ giống từng byte khi cùng phiên bản PyArrow. Nếu hai bản phát hành khác `versions pyarrow`, SHA-256 của bảng có thể khác dù mọi giá trị giống nhau; muốn kết luận thì chạy lại với cùng phiên bản, theo `uv.lock`.

## Báo cáo

`<output_dir>/pipeline_report.json` được ghi lại trước mỗi bước và khi kết thúc, nằm ngoài bản phát hành. Mỗi lần chạy ghi đè báo cáo trước đó trong cùng thư mục.

| Trường | Ý nghĩa |
| --- | --- |
| `dataset_version` | Phiên bản được yêu cầu |
| `status` | `completed`, `stopped`, hoặc `running` nếu pipeline đang chạy hay đã bị tắt |
| `started_at` | Thời điểm bắt đầu, theo UTC |
| `git_commit` | Commit của mã và cấu hình |
| `config`, `subset` | Đường dẫn cấu hình pipeline và cấu hình tập con (null nếu không khai báo) |
| `inventory` | `path` và `sha256` của inventory |
| `stages` | Các bước đã chạy, theo thứ tự: `stage` và `outcome`. `outcome` là `completed`, `completed_with_errors` (đủ kết quả, bước trả exit 1 vì có mẫu lỗi hoặc phát hiện) hoặc `stopped`. Kèm các [số đo](#hiệu-năng) của bước |
| `stopped` | `stage` và `reason` của bước dừng; null nếu không dừng. Khi lỗi nằm ở chính pipeline, `stage` là bước vừa xong hoặc sắp chạy; bước đã xong vẫn có `outcome` và số đo của nó trong `stages` |
| `environment` | `platform` (hệ điều hành), `processor` (CPU), `physical_cpus` và `logical_cpus` (số nhân vật lý và logic), `memory_bytes` (RAM của máy), `versions` (phiên bản công cụ, như trong Manifest phát hành) |
| `measurement` | Giới hạn của cách đo: `file_cache` và `peak_rss` |
| `performance` | [Số đo của cả lần chạy](#hiệu-năng); null khi `status` là `running` |
| `qa` | [Tóm tắt QA](#qa); null nếu không có bản phát hành |

### QA

Đếm từ bản phát hành sau khi nó qua kiểm tra, nên không gồm mẫu bị loại, trừ `excluded`.

| Trường | Ý nghĩa |
| --- | --- |
| `samples` | Số mẫu trong bản phát hành |
| `samples_by_status` | Số mẫu theo Kết luận QA: `pass`, `review`, `fail`, và `no_verdict` khi không có kết luận (`qa_status` trống). Không có kết luận không phải là pass |
| `findings_by_type` | Số phát hiện theo loại; phát hiện của một cặp camera đếm một lần. Loại không có phát hiện nào thì không được liệt kê |
| `excluded` | Các mẫu bị loại và lý do, như trong Manifest phát hành |

### Hiệu năng

Báo cáo chỉ đo, mỗi bước một lần. `performance` ghi lượng video của lần chạy:

| Trường | Ý nghĩa |
| --- | --- |
| `frames` | Số frame trong Manifest frame, tức mọi frame `frames build` giải mã được từ mọi mẫu |
| `video_s` | Tổng thời lượng khai báo, tính bằng giây, của các **mẫu** cho ra ít nhất một frame. Take một phút có bốn camera là bốn phút. Mẫu không khai báo thời lượng không được cộng; null nếu có frame mà không mẫu nào khai báo |
| `samples_without_duration` | Số mẫu có frame nhưng không khai báo thời lượng. Lớn hơn 0 thì `video_s` và giờ video/giờ thấp hơn thực tế |
| `pipeline` | Các số đo dưới đây, của cả lần chạy |

`frames`, `video_s` và `samples_without_duration` là null khi `frames build` bị dừng hoặc không đếm được từ kết quả của nó; khi đó mọi tốc độ cũng là null.

| Số đo | Của một bước | Của cả lần chạy (`performance.pipeline`) |
| --- | --- | --- |
| `wall_s` | Thời gian thực, tính bằng giây, từ lúc tạo tiến trình của bước đến lúc nó kết thúc, gồm cả nạp thư viện | Từ khi `run` bắt đầu, gồm cả kiểm tra đầu vào và phần pipeline tự đo, đến khi kết thúc bước cuối và tóm tắt QA. Lớn hơn tổng của các bước |
| `frames_per_s` | `performance.frames` chia cho `wall_s` của bước | `performance.frames` chia cho `wall_s` của cả lần chạy |
| `video_hours_per_hour` | `performance.video_s` chia cho `wall_s` của bước: số giờ video xử lý được trong một giờ. 1 là bằng tốc độ phát của một camera | `performance.video_s` chia cho `wall_s` của cả lần chạy |
| `peak_rss_bytes` | RAM đỉnh, đo bên trong tiến trình của chính bước đó, gồm cả thư viện đã nạp | RAM đỉnh lớn nhất trong các bước, vì các bước chạy lần lượt; không gồm tiến trình điều phối |
| `written_bytes` | Tổng kích thước các file trong thư mục kết quả được tạo mới hoặc ghi lại, đo khi bước kết thúc. Không gồm file tạm đã xóa và báo cáo này | Tổng của các bước |

Mọi bước dùng chung một tử số, kể cả bước đọc bảng thay vì giải mã video, nên có thể so các bước với nhau. Một frame được nhiều bước đọc vẫn chỉ tính một lần trong số đo của cả lần chạy.

Khi pipeline dừng, các bước đã xong vẫn có đủ số đo. Bước bị dừng và cả lần chạy có `frames_per_s` và `video_hours_per_hour` là null, vì không biết chúng đã xử lý bao nhiêu frame; các số đo còn lại tính đến lúc dừng. Bước bị tắt giữa chừng không trả được RAM đỉnh, nên `peak_rss_bytes` của nó và của cả lần chạy là null.

Giới hạn khi so sánh:

- Cache của hệ điều hành không được kiểm soát: bước sau, hoặc lần chạy sau, có thể đọc video nhanh hơn vì file đã nằm trong cache.
- RAM đỉnh không gồm các tiến trình FFprobe mà bước gọi, và chỉ đo được trên Windows; trên hệ điều hành khác là null.
- Thời lượng khai báo của video bị cắt cụt có thể dài hơn phần giải mã được.
- File do chương trình khác ghi vào thư mục kết quả trong lúc chạy cũng được tính vào `written_bytes`.
- Chỉ so số đo giữa các lần chạy có cùng `environment` và cùng inventory.

Báo cáo chứa checksum của inventory: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR.
