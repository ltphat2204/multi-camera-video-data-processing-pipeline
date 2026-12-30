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

Pipeline dừng ngay và trả exit 1 khi một bước kết thúc bằng thông báo lỗi hoặc exception, bị tắt, hoặc khi bước đóng gói hay kiểm tra không đạt. Khi đó không có bản phát hành, kể cả khi thư mục kết quả còn đủ kết quả của lần chạy trước. Nếu bước kiểm tra không đạt, bản phát hành vừa tạo bị xóa. Commit đổi giữa chừng thì `release build` từ chối đóng gói.

Exit 0 nghĩa là bản phát hành đã tạo và qua kiểm tra.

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
| `stages` | Các bước đã chạy, theo thứ tự: `stage` và `outcome`. `outcome` là `completed`, `completed_with_errors` (đủ kết quả, bước trả exit 1 vì có mẫu lỗi hoặc phát hiện) hoặc `stopped` |
| `stopped` | `stage` và `reason` của bước dừng; null nếu không dừng |

Báo cáo chứa checksum của inventory: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR.
