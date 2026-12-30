# Multi-Camera Video Data Processing Pipeline

Thu nhận, kiểm tra và đóng gói video nhiều góc nhìn của cùng một hoạt động thành dataset có phiên bản.

## Language

**Take**:
Một đoạn hoạt động được nhiều **Camera** ghi cùng lúc, định danh bằng tên take của nguồn.
_Avoid_: Clip, capture, session

**Camera**:
Một góc nhìn trong một **Take**. Tên camera chỉ có nghĩa khi đi cùng take: `cam01` của hai take khác nhau là hai camera khác nhau.
_Avoid_: View, device, stream

**Mẫu**:
Video của một **Camera** trong một **Take**.
_Avoid_: File, record

**Inventory**:
Danh sách các **Mẫu** phải có, kèm checksum. Một mẫu bị mất trên đĩa vẫn nằm trong inventory.
_Avoid_: Danh sách file quét được, manifest

**Mẫu hợp lệ**:
**Mẫu** có mặt, đúng checksum trong **Inventory**, đọc được thông số và giải mã được frame đầu. Không khẳng định toàn bộ video giải mã được hay đạt chất lượng.
_Avoid_: Mẫu sạch, mẫu đạt QA

**Camera thiếu**:
**Camera** có trong **Inventory** của một **Take** nhưng không cho ra frame nào dùng được. Camera không có trong inventory thì không phải camera thiếu.
_Avoid_: Missing stream, mất luồng

**Manifest nguồn**:
Danh sách file và checksum do nhà cung cấp dataset phát hành.
_Avoid_: Inventory, manifest

**Manifest frame**:
Danh sách các frame giải mã được của từng **Mẫu**, kèm **Thời điểm trình chiếu**. Frame không có thời điểm trình chiếu vẫn nằm trong danh sách.
_Avoid_: Manifest, bảng timestamp

**Thời điểm trình chiếu**:
Thời điểm một frame được hiển thị, tính trên trục thời gian của chính video đó. Không suy ra từ số thứ tự frame.
_Avoid_: Thời điểm ghi, timestamp (khi không nói rõ loại)

**Thời điểm ghi**:
Thời điểm cảm biến của **Camera** thu nhận frame. Không suy ra được từ riêng **Thời điểm trình chiếu**.
_Avoid_: Thời điểm trình chiếu, capture time

**Camera tham chiếu**:
**Camera** mà các frame của nó làm trục để ghép quan sát trong một **Take**. Không có nghĩa là camera đó đúng giờ hơn các camera khác.
_Avoid_: Camera chuẩn, master camera

**Frame có đối ứng**:
Frame ghép được với một frame của camera khác trong cùng **Take**, với sai lệch **Thời điểm trình chiếu** không quá mức cho phép. Không khẳng định hai frame được ghi cùng lúc.
_Avoid_: Frame đồng bộ, frame khớp

**Offset**:
Độ lệch không đổi giữa trục thời gian của một **Camera** và các camera còn lại trong **Take**.
_Avoid_: Delay, lệch sync

**Drift**:
Độ lệch tăng hoặc giảm dần theo thời gian giữa trục thời gian của một **Camera** và các camera còn lại trong **Take**.
_Avoid_: Offset, lệch sync

**Frame gap**:
Khoảng giữa hai frame liền nhau dài hơn chu kỳ frame vì mất frame ở giữa.
_Avoid_: Thiếu coverage, dropped frame

**Thiếu coverage**:
**Camera** bắt đầu muộn hoặc kết thúc sớm hơn các camera còn lại trong **Take**, trong khi nhịp frame vẫn bình thường.
_Avoid_: Frame gap, offset

**Đứng hình**:
Đoạn có các frame liền nhau gần như giống hệt nhau dù **Thời điểm trình chiếu** vẫn tăng. Chỉ là nghi vấn, vì cảnh tĩnh thật cũng có thể như vậy.
_Avoid_: Duplicate frame, frame trùng

**Phát hiện**:
Một điều bất thường mà QA ghi nhận ở một **Camera** (hoặc một cặp camera khi không biết bên nào sai), kèm loại và khoảng thời gian. Là lỗi chắc chắn hoặc **Nghi vấn**.
_Avoid_: Cảnh báo, issue

**Nghi vấn**:
**Phát hiện** mà dữ liệu chưa đủ để kết luận là lỗi, cần người xem lại.
_Avoid_: Lỗi, cảnh báo

**Tập đối chứng**:
Các ca tạo từ video đã có, mỗi ca có đúng một lỗi biết trước hoặc không có lỗi, dùng để đánh giá QA.
_Avoid_: Test set, dữ liệu giả

**Tập chọn ngưỡng**:
Phần của **Tập đối chứng** chỉ dùng để chọn ngưỡng, tách khỏi các ca dùng để đánh giá.
_Avoid_: Tập huấn luyện, tập đánh giá

**Mờ**:
Đoạn có frame mất chi tiết trên toàn khung hình so với mức nét thường của chính **Camera** đó, do mất nét hoặc nhòe chuyển động (`blur`). Chỉ là **Nghi vấn**.
_Avoid_: Mất nét (khi gồm cả nhòe chuyển động), che khuất

**Che khuất**:
Đoạn có vật ở gần ống kính che một phần khung hình: phần bị che mất chi tiết trong khi phần còn lại vẫn nét (`occlusion`). Chỉ là **Nghi vấn**. Người đi lại hoặc đứng gần camera là nội dung bình thường, không phải che khuất.
_Avoid_: Mờ, vật bị vật khác che

**Sai phơi sáng**:
Đoạn có frame quá tối (`underexposed`) hoặc quá sáng (`overexposed`), đo bằng độ sáng trung bình của cả frame. Là **Nghi vấn** khi hình còn thông tin, vì cảnh tối thật trông giống thiếu sáng.
_Avoid_: Lỗi ánh sáng, mờ

**Kết luận QA**:
Đánh giá chung của một **Camera** từ giải mã, thời gian và hình ảnh, lấy kết quả xấu nhất: fail khi có lỗi chắc chắn, review khi chỉ có **Nghi vấn**, pass khi không có **Phát hiện**. **Phát hiện** của một cặp camera được tính cho cả hai. Camera không chấm được trọn vẹn và không có lỗi chắc chắn thì không có kết luận.
_Avoid_: Điểm chất lượng, mẫu đạt

**Bản phát hành**:
Tập bảng, **Manifest phát hành** và tham chiếu video của một phiên bản dataset, không đổi sau khi phát hành.
_Avoid_: Bản build, export, snapshot

**Mẫu bị loại**:
**Mẫu** có trong **Inventory** nhưng không được đưa vào **Bản phát hành** vì file bị mất hoặc sai checksum; được ghi lại kèm lý do. Mẫu không đọc được hoặc có **Kết luận QA** là fail thì không phải mẫu bị loại.
_Avoid_: Mẫu lỗi, mẫu fail

**Manifest phát hành**:
Mô tả nội dung, nguồn gốc và checksum của một **Bản phát hành**. Khác với **Manifest nguồn** và **Manifest frame**.
_Avoid_: Manifest, inventory
