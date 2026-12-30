# Hợp đồng bàn giao

Cách một project khác (P02) đọc [bản phát hành](release.md) mà không cần mã của project này. Hợp đồng chỉ gồm hai file có sẵn trong bản phát hành: Manifest phát hành (`manifest.json`) và bảng `recordings` (`recordings.parquet`). Bên nhận cần thư mục bản phát hành và thư mục gốc chứa video.

## Các trường

| Trường | Vị trí | Ý nghĩa |
| --- | --- | --- |
| `take_id` | `recordings.take_id` | Take của mẫu |
| `camera_id` | `recordings.camera_id` | Camera trong take. `cam01` của hai take là hai camera khác nhau, nên khóa của mẫu là cả `take_id` và `camera_id` |
| URI | `recordings.uri` | Video, tính từ thư mục gốc của dữ liệu |
| Quy ước timestamp | `timestamp_convention` trong `manifest.json` | Câu mô tả cho người đọc, áp dụng cho mọi mẫu; xem [Thời gian](#thời-gian) |
| QA status | `recordings.qa_status` | `pass`, `review`, `fail` hoặc null; xem [QA status](#qa-status) |
| `dataset_version` | `dataset_version` trong `manifest.json` | Phiên bản dữ liệu, áp dụng cho mọi mẫu |

Trước khi đọc bảng, kiểm tra `schema_version` trong `manifest.json` (hiện là `1`) và SHA-256 của bảng, ghi ở `files["<bảng>.parquet"].sha256`. Gặp `schema_version` lạ hoặc sai checksum thì dừng.

## URI

`uri` là đường dẫn tương đối, dùng dấu `/`. Đường dẫn trên máy là thư mục gốc của dữ liệu nối với `uri`: với thư mục gốc `D:/ego`, `data/raw/take_a/cam01.mp4` là `D:/ego/data/raw/take_a/cam01.mp4`. Thư mục gốc là thư mục chứa `data/`, không phải thư mục bản phát hành. Nên từ chối `uri` là đường dẫn tuyệt đối hoặc có `..`.

Muốn biết video còn đúng hay không thì so SHA-256 của file với `recordings.sha256`.

## QA status

| `qa_status` | Ý nghĩa | Cách dùng |
| --- | --- | --- |
| `pass` | Mọi bước chấm trọn vẹn và không có phát hiện | Dùng được |
| `review` | Mọi bước chấm trọn vẹn, chỉ có nghi vấn | Tùy mục đích; xem phát hiện trong `qa_events` |
| `fail` | Có lỗi chắc chắn; có thể không đọc được video | Không nên dùng |
| null | Không có kết luận: có bước không chấm được trọn vẹn, và không có lỗi chắc chắn | **Không phải `pass`**; lý do ở `recordings.qa_detail` |

Lọc bằng danh sách được phép, như `qa_status` thuộc `pass` hoặc `review`. Điều kiện "khác `fail`" viết bằng Python sẽ nhận nhầm cả mẫu không có kết luận. Quy tắc đầy đủ ở [Kết luận QA](release.md#kết-luận-qa).

## Thời gian

`frames.timestamp_s` là **thời điểm trình chiếu**: PTS × `time_base`, tính bằng giây trên trục thời gian của chính video đó. Nó không phải **thời điểm ghi**, tức lúc cảm biến thu nhận frame. Vì vậy:

- Hai camera có cùng `timestamp_s` thì chưa chắc đã ghi cùng lúc.
- Không tính thời điểm từ `frame_index` và tốc độ frame; hãy đọc `timestamp_s`. Frame thiếu PTS có giá trị null.

## Ghép camera

Bảng `alignment` ghép frame của camera tham chiếu với từng camera còn lại trong take, theo thời điểm trình chiếu gần nhất:

- Chỉ lấy dòng có `status` là `matched`. Dòng `unmatched` là frame không có đối ứng, và để trống phía còn lại.
- `reference_camera_id`, `reference_frame_index` và `camera_id`, `frame_index` cùng với `take_id` trỏ tới hai dòng của `frames`.
- `delta_s` là chênh lệch thời điểm trình chiếu. `capture_delta_s` là chênh lệch thời điểm ghi theo ước lượng của nguồn; null khi nguồn không đủ dữ liệu, không phải là 0.
- Bảng có cả camera `fail` hoặc không có kết luận: lọc `recordings` trước, rồi chỉ giữ dòng mà cả hai camera đều được chọn.
- Camera tham chiếu chỉ là trục để ghép, không có nghĩa là đúng giờ hơn. Muốn ghép hai camera không phải tham chiếu thì nối chúng qua cùng `reference_frame_index`.

Ví dụ truy vấn ở [Truy vấn](release.md#truy-vấn); mọi cột được mô tả trong `data_dictionary.md` của bản phát hành.

## Mẫu bị loại

Mẫu có file bị mất hoặc sai checksum không có trong bảng nào. `excluded` trong `manifest.json` ghi `take_id`, `camera_id` và [`reason`](release.md#mẫu-bị-loại) của từng mẫu. Bản phát hành cũ không có trường này: khi đó mọi mẫu trong inventory đều có trong bảng. Đừng giả định take nào cũng đủ camera.

Mẫu `fail` không phải mẫu bị loại: nó vẫn nằm trong bảng.

## Phiên bản

- `dataset_version` có dạng `MAJOR.MINOR.PATCH`: `MAJOR` tăng khi schema không còn tương thích, `MINOR` khi thêm dữ liệu hoặc thêm cột, `PATCH` khi sửa giá trị. Hãy ghi lại phiên bản đã dùng để huấn luyện. Phiên bản đã phát hành không bao giờ đổi.
- `schema_version` là số riêng, chỉ tăng khi code đọc phải đổi. Bên nhận nên bỏ qua cột và trường lạ, nhưng từ chối `schema_version` lạ.

## Chương trình đọc mẫu

[`examples/read_release.py`](../../examples/read_release.py) là một file độc lập, chỉ cần Python 3.12 trở lên và PyArrow. Chép nó sang project khác rồi chạy với thư mục bản phát hành và thư mục gốc của dữ liệu:

```
python read_release.py outputs/releases/1.0.0 . --qa-status pass review
```

Mỗi mẫu là một dòng JSON gồm các trường ở [trên](#các-trường) và `path`, đường dẫn trên máy. Không có `--qa-status` thì in mọi mẫu, kể cả mẫu không có kết luận với `qa_status` là `null`. Khi có `--qa-status`, mẫu không có kết luận không bao giờ được chọn. Trong Python, gọi `read_samples(release, data_root, ["pass"])` để nhận danh sách tương ứng.

Chương trình trả exit 1 kèm lý do khi `schema_version` lạ, `recordings` sai checksum, `uri` nằm ngoài thư mục gốc, hoặc file thiếu hay sai cấu trúc. Nó chỉ đọc hai file của hợp đồng, không kiểm tra các bảng khác và không mở video.

Kết quả chứa thông tin của dataset: chỉ giữ trên máy. Xem [quyền sử dụng](../../data/README.md#nguồn-và-quyền-sử-dụng).
