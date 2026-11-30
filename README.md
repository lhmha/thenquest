# ThenQuest — Học điều hay, giữ bản sắc

## Chạy Streamlit
Python 3.10+.
```
pip install -r requirements.txt
streamlit run app.py
```
Giao diện HTML/CSS/JS là custom component của Streamlit; Python xử lý điểm, vòng thi, lịch sử, đổi quà và Google OIDC. Mặc định vòng 1 mở, đặt biến môi trường OPEN_ROUNDS=10 để mở 10 vòng. Không có giao diện quản trị.

## Xem trước giao diện không cần Streamlit
```
python -m http.server 8000
```
Mở http://localhost:8000/frontend/. Chọn Đăng nhập → Trải nghiệm bản demo. Dữ liệu demo lưu trong localStorage, không phải dữ liệu thi chính thức. Các video nằm trong thư mục `static/`. Streamlit phục vụ chúng qua `app/static/`. Bộ 200 câu hỏi lấy từ Word của nhóm.

## Google và deploy
1. Tạo repository GitHub và tải các file dự án lên (không tải secrets.toml hoặc thenquest.db).
2. Tại https://share.streamlit.io tạo app, chọn repository, main file `app.py`.
3. Trong Google Cloud Console tạo OAuth Web application và thêm redirect URI `https://TEN-APP.streamlit.app/oauth2callback`. Điền thông tin vào Streamlit Secrets theo `.streamlit/secrets.example.toml` (thay tất cả giá trị mẫu; cookie secret ngẫu nhiên mạnh). Khi có OAuth, chế độ khách demo bị tắt. Đăng ký/đăng nhập sử dụng cùng một Google OAuth flow; tài khoản mới được tạo tự động.
4. SQLite hiện dùng để thử nghiệm. Cần thay bằng DB bền vững như PostgreSQL/Supabase trước khi thi chính thức (ổ đĩa Streamlit Cloud có thể bị reset). Kiểm tra quyền công bố hình ảnh/video học sinh và chỉ sử dụng tên hiển thị phù hợp trên bảng xếp hạng. Điểm xếp hạng tổng hợp là tổng điểm thi cao nhất mỗi vòng, không giảm khi đổi quà; điểm video chỉ tính số dư quà. Video completion phía trình duyệt chưa chống gian lận hoàn toàn. Bộ câu hỏi có đáp án phục vụ ôn luyện; không phù hợp kỳ thi bảo mật cao.

## Phạm vi kiểm thử
Cú pháp Python được kiểm tra; phần frontend được mở và thử nghiệm trong Chromium. Môi trường tạo file không có Streamlit và không thể cài qua pip, nên chưa kiểm thử kết nối custom component/OAuth/SQLite end-to-end, chưa deploy công khai. Hình ảnh là tài sản trích từ mockup, bố cục được dựng lại bằng HTML/CSS nên không cam kết giống từng pixel.

## Thiết lập Google nhanh
Chạy `python setup_google.py` sau khi tạo OAuth Web client tại https://console.cloud.google.com/auth/clients. Script hỏi Client ID và Client Secret (ẩn khi nhập), tạo cookie secret ngẫu nhiên và ghi `.streamlit/secrets.toml`. Với Cloud, sao chép nội dung file vào Advanced settings / Secrets của app, không commit lên GitHub. Redirect URI phải trùng tuyệt đối với URI đăng ký trên Google. Chế độ Testing cần thêm test users; khi công bố chính thức cần cấu hình Audience phù hợp. Hai tab đăng nhập/đăng ký cùng dùng Google OIDC; tài khoản mới được tạo theo Google subject. Không cần mật khẩu riêng. Đã bỏ liên kết kho học liệu bên ngoài. Chưa có thông tin OAuth thực tế và chưa kiểm thử live.
