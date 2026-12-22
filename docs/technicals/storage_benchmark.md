# So sánh CSV và Parquet

So dung lượng và thời gian đọc của ba cách lưu bảng `frames` trong một [bản phát hành](release.md):

```
uv run python -m src.release benchmark 1.0.0
```

Lệnh nhận `--output-dir` như `release build`, chỉ đọc `frames.parquet` của phiên bản đó và ghi `<output-dir>/storage_benchmark.json`, đè kết quả cũ. Bản phát hành không bị thay đổi. File đo nằm trong thư mục tạm `.tmp-*` của `<output-dir>` và được xóa khi lệnh kết thúc; nếu tiến trình bị tắt đột ngột, có thể còn thư mục này, xóa được.

| Định dạng | Cách lưu |
| --- | --- |
| `csv` | Một file CSV, ô trống là null |
| `parquet` | Một file Parquet zstd, như trong bản phát hành |
| `parquet_by_take` | Parquet zstd chia partition theo take: `take_id=<take>/` |

Mỗi định dạng được đo ở hai quy mô: dữ liệu thật (`real`), và dữ liệu nhân bản 200 lần (`replicated`), trong đó mỗi bản sao có `take_id` riêng, dạng `<take>_copy000`.

## Cách đo

Cả ba được mở bằng `pyarrow.dataset` với cùng schema, rồi đọc bằng `to_table(columns=..., filter=...)`. Thời gian gồm cả mở dataset, vì tìm file là một phần chi phí của partition.

Trước khi đo, lệnh so kết quả của từng phép đọc với bảng gốc, không xét thứ tự dòng. Có định dạng trả về dữ liệu khác thì lệnh dừng với exit 1 và không ghi kết quả. Bước này đọc mọi file một lần, nên khi đo, file đã nằm trong cache của hệ điều hành.

## Kết quả

| Trường | Ý nghĩa |
| --- | --- |
| `dataset_version`, `table` | Phiên bản và bảng được đo |
| `environment` | Hệ điều hành, CPU, RAM, phiên bản Python và PyArrow |
| `repeats` | Số lần đo; mỗi thời gian là trung vị của các lần này |
| `file_cache` | Ghi chú rằng file được đọc từ cache của hệ điều hành |
| `two_columns` | Hai cột dùng cho `read_two_columns_s` |
| `scales` | Kết quả của từng quy mô |

Mỗi quy mô có `replicated` (có phải dữ liệu nhân bản không), `copies`, số dòng `rows`, số take `takes`, số dòng của take được lọc `filtered_rows`, và `formats`. Mỗi định dạng có:

| Trường | Ý nghĩa |
| --- | --- |
| `files`, `bytes` | Số file và tổng dung lượng |
| `read_all_s` | Thời gian đọc hết, tính bằng giây |
| `read_two_columns_s` | Thời gian đọc hai cột của mọi dòng |
| `filter_take_s` | Thời gian đọc mọi cột của một take |

## Khi đọc kết quả

- Không dùng dung lượng của `parquet` ở quy mô nhân bản để dự đoán dataset lớn thật. Các bản sao chỉ khác `take_id`, nên Parquet lưu mỗi giá trị lặp lại một lần trong dictionary và file nhỏ hơn nhiều so với dữ liệu thật cùng số dòng. `parquet_by_take` ít được lợi hơn vì mỗi file có dictionary riêng. Các thời gian đọc cũng chịu ảnh hưởng này.
- Ở quy mô thật, thời gian chỉ vài mili giây, nên chênh lệch nhỏ không có ý nghĩa.
- Partition giúp bỏ qua file của take khác, nhưng phải liệt kê mọi thư mục và mở nhiều file nhỏ. Nó chỉ có lợi khi phần dữ liệu bỏ qua lớn hơn chi phí đó.
- `parquet` ghi theo mặc định của PyArrow, tối đa 1.048.576 dòng mỗi row group. Bảng nhỏ hơn mức này chỉ có một row group, nên lọc một take vẫn phải đọc cả file.
- Kết quả không nói gì về ổ đĩa nguội, ổ đĩa mạng hay object storage.

Kết quả chứa số liệu của dataset: chỉ giữ trên máy, không commit, không đính kèm vào issue hay PR.
