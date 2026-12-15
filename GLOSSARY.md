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
