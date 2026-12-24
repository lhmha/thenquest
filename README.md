# ThenQuest — Học điều hay, giữ bản sắc

## Chạy Streamlit
Python 3.10+.
```
pip install -r requirements.txt
streamlit run app.py
```
Giao diện HTML/CSS/JS là custom component của Streamlit; Python xử lý điểm, vòng thi, lịch sử, đổi quà và Google OIDC. Hiện mở 10 vòng. Trang quản trị tại ?admin=1 dành riêng cho Google account được cấp quyền.

## Xem trước giao diện không cần Streamlit
```
python -m http.server 8000
```
Mở http://localhost:8000/frontend/. Chọn Đăng nhập → Trải nghiệm bản demo. Dữ liệu demo lưu trong localStorage, không phải dữ liệu thi chính thức. Các video nằm trong thư mục `static/`. Streamlit phục vụ chúng qua `app/static/`. Bộ 200 câu hỏi lấy từ Word của nhóm.

## Google và deploy
1. Tạo repository GitHub và tải các file dự án lên (không tải secrets.toml hoặc thenquest.db).
2. Tại https://share.streamlit.io tạo app, chọn repository, main file `app.py`.
3. Trong Google Cloud Console tạo OAuth Web application và thêm redirect URI `https://TEN-APP.streamlit.app/oauth2callback`. Điền thông tin vào Streamlit Secrets theo `.streamlit/secrets.example.toml` (thay tất cả giá trị mẫu; cookie secret ngẫu nhiên mạnh). Khi có OAuth, chế độ khách demo bị tắt. Đăng ký/đăng nhập sử dụng cùng một Google OAuth flow; tài khoản mới được tạo tự động.
4. SQLite chỉ dùng để thử nghiệm. Để thi chính thức, cấu hình PostgreSQL/Supabase theo hướng dẫn bên dưới (ổ đĩa Streamlit Cloud có thể bị reset). Kiểm tra quyền công bố hình ảnh/video học sinh và chỉ sử dụng tên hiển thị phù hợp trên bảng xếp hạng. Điểm xếp hạng tổng hợp là tổng điểm thi cao nhất mỗi vòng, không giảm khi đổi quà; điểm video chỉ tính số dư quà. Video completion phía trình duyệt chưa chống gian lận hoàn toàn. Bộ câu hỏi có đáp án phục vụ ôn luyện; không phù hợp kỳ thi bảo mật cao.

## Phạm vi kiểm thử
Cú pháp Python được kiểm tra; phần frontend được mở và thử nghiệm trong Chromium. Môi trường tạo file không có Streamlit và không thể cài qua pip, nên chưa kiểm thử kết nối custom component/OAuth/SQLite end-to-end, chưa deploy công khai. Hình ảnh là tài sản trích từ mockup, bố cục được dựng lại bằng HTML/CSS nên không cam kết giống từng pixel.

## Thiết lập Google nhanh
Chạy `python setup_google.py` sau khi tạo OAuth Web client tại https://console.cloud.google.com/auth/clients. Script hỏi Client ID và Client Secret (ẩn khi nhập), tạo cookie secret ngẫu nhiên và ghi `.streamlit/secrets.toml`. Với Cloud, sao chép nội dung file vào Advanced settings / Secrets của app, không commit lên GitHub. Redirect URI phải trùng tuyệt đối với URI đăng ký trên Google. Chế độ Testing cần thêm test users; khi công bố chính thức cần cấu hình Audience phù hợp. Hai tab đăng nhập/đăng ký cùng dùng Google OIDC; tài khoản mới được tạo theo Google subject. Không cần mật khẩu riêng. Đã bỏ liên kết kho học liệu bên ngoài. Chưa có thông tin OAuth thực tế và chưa kiểm thử live.


## Database bền vững (Supabase/PostgreSQL)

1. Tạo project mới trên https://supabase.com/dashboard. Dùng project riêng cho ThenQuest.
2. Trong dashboard chọn Connect → Session pooler (IPv4, cổng 5432). Lấy URL PostgreSQL và điền mật khẩu database của project. Nếu mật khẩu có ký tự đặc biệt, URL-encode phần mật khẩu. Tham khảo https://supabase.com/docs/guides/database/connecting-to-postgres .
3. Trong **Streamlit Cloud → App settings → Secrets**, giữ nguyên phần `[auth]` Google đã cấu hình và thêm các phần sau (thay giá trị mẫu, không commit):

```toml
[database]
url = "postgresql://postgres.PROJECT_REF:YOUR_DB_PASSWORD@POOLER_HOST:5432/postgres?sslmode=require"
required = true

[admin]
emails = ["YOUR_VERIFIED_GOOGLE_EMAIL"]
google_subjects = []
```

Cũng có thể dùng biến môi trường `THEN_DATABASE_URL` và `THEN_REQUIRE_POSTGRES=1`. Không đặt URL thật trong mã nguồn, CI, GitHub hay chat. Dùng kết nối mã hóa TLS; URL ví dụ bật `sslmode=require`. Nếu cần kiểm tra danh tính máy chủ đầy đủ, cấu hình thêm chứng chỉ CA theo hướng dẫn Supabase và `sslmode=verify-full`.

Ứng dụng tự tạo bảng trong schema riêng `thenquest` khi chạy lần đầu; không thêm schema này vào danh sách Exposed schemas của Supabase Data API và không cấp quyền cho `anon` hoặc `authenticated`. Có thể xem bảng trong Supabase Table Editor bằng cách chọn schema `thenquest`. Tài khoản Google OIDC hiện tại vẫn được dùng, không cần Supabase Auth.

Khi không cấu hình URL, bản local dùng SQLite như trước. Khi `required=true`, ứng dụng yêu cầu cả PostgreSQL và Google OAuth hợp lệ; không tự chuyển xuống SQLite nếu kết nối lỗi. Dữ liệu mẫu mặc định tắt khi dùng PostgreSQL hoặc xác thực Google; có thể bật riêng khi demo bằng `THEN_SAMPLE_DATA=1`.

### Quản trị & Excel
Đăng nhập Google bằng tài khoản quản trị được khai báo trong `[admin]`, sau đó mở URL ứng dụng với `?admin=1`. Chỉ tài khoản Google đã xác minh email trong allowlist hoặc Google subject được chỉ định trực tiếp mới được truy cập (không dùng email mà học sinh nhập trong hồ sơ). Danh sách trống có nghĩa không có admin; khi token Google hết hạn, cần đăng xuất rồi đăng nhập lại.
Trang quản trị chỉ đọc; có thống kê học sinh, lượt thi và lịch sử video, xuất XLSX với ba sheet. Tài khoản demo không được đưa vào báo cáo. SĐT/email hồ sơ chỉ hiển thị và xuất khi admin chọn mục tương ứng. Giữ báo cáo trong phạm vi ban tổ chức; không đăng lên GitHub.

### Chuyển dữ liệu SQLite đã có
**Không xóa bản cũ hoặc bật app production trên DB mới trước khi import.** Tạm dừng ghi ở app cũ, sao lưu riêng file SQLite (dùng SQLite backup API nếu đang dùng WAL), lưu bản sao ở máy tin cậy. Nếu schema quá cũ, khởi chạy bản hiện tại với một bản sao riêng để hoàn thành migrations trước, không dùng file gốc.
Trên máy có bản sao và code mới:

```bash
pip install -r requirements.txt
python migrate_sqlite.py /path/to/private-backup.db
```

Script yêu cầu URL PostgreSQL qua nhập ẩn (hoặc lấy `THEN_DATABASE_URL` từ môi trường), không in mật khẩu, kiểm tra schema SQLite và số dòng. Import chỉ cho phép database đích chưa có dữ liệu người dùng, đồng thời giữ nguyên UID Google, điểm, lượt thi, lịch sử đổi quà và video. Toàn bộ import chạy trong một transaction; nếu lỗi sẽ rollback. Bảng mẫu và migration metadata không phải dữ liệu học sinh, được khởi tạo riêng. Sau import, kiểm tra số tài khoản và điểm thi, rồi mới bật deployment. Nếu dữ liệu cũ đã bị xóa khỏi ổ đĩa Streamlit Cloud, cần backup có sẵn để khôi phục.

### Kiểm thử
```bash
python -m unittest discover -s tests -v
```
CI dùng database PostgreSQL test riêng. Không chạy thử nghiệm trên DB production; test PostgreSQL từ chối URL không phải localhost và database `thenquest_test`. Cần xác nhận OAuth/Streamlit và kết nối project Supabase thật sau khi cấu hình.

### Hiệu năng
- PostgreSQL dùng pool kết nối có giới hạn (1–5 kết nối mỗi tiến trình) và Session pooler. Không phải mở lại kết nối cho từng thao tác.
- Hồ sơ và điểm hiển thị được cache riêng trong **phiên** tối đa 15 giây; khi ghi hồ sơ, nộp bài hoặc nhận điểm, cache của phiên đó được xóa để đọc kết quả thật ngay. Không cache chéo tài khoản.
- Bảng xếp hạng/giải thưởng được tải khi học sinh mở mục tương ứng, làm mới khi mở lại sau 20 giây. Kết quả tuần/tháng dùng một truy vấn chung. Báo cáo quản trị đọc trực tiếp database; chấm điểm và chống cộng điểm trùng giữ nguyên giao dịch.
- Không cần chỉnh lại Streamlit Secrets hoặc tạo bảng mới khi cập nhật bản tối ưu. Lần mở đầu sau khi Streamlit ngủ vẫn có thể chậm do khởi động dịch vụ và tải nội dung.
- Bộ kiểm thử bao gồm xác nhận không truy vấn lại ở rerun còn cache, tải xếp hạng theo yêu cầu, xóa cache đúng tài khoản, giao dịch điểm và tái sử dụng kết nối PostgreSQL.
