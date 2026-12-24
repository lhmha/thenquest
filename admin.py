"""Read-only administration: allowlisted, verified Google identities only."""
import hashlib
import math
import time
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def _allowlist(config, key):
    values = config.get(key, [])
    if not isinstance(values, (list, tuple)):
        return set()
    return {v.strip() for v in values if isinstance(v, str) and v.strip()}


def admin_allowed(auth, logged, claims, config, now=None):
    if not auth or not logged:
        return False
    try:
        if claims.get("iss") not in ("https://accounts.google.com", "accounts.google.com"):
            return False
        expiry = float(claims.get("exp", 0))
        if not claims.get("sub") or not math.isfinite(expiry) or expiry <= (time.time() if now is None else now):
            return False
        subjects = _allowlist(config,"google_subjects")
        emails = {v.casefold() for v in _allowlist(config,"emails")}
        if str(claims["sub"]) in subjects:
            return True
        email = claims.get("email")
        return bool(claims.get("email_verified") is True and isinstance(email, str) and email.strip().casefold() in emails)
    except (TypeError, ValueError, KeyError):
        return False


def _student_code(uid):
    # Stable report identifier without revealing the Google subject.
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()[:20]


def report_data(c, include_contacts=False):
    """Official users only; never expose raw Google subjects in reports."""
    if c.postgres:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    contact_columns = ",u.phone,u.email" if include_contacts else ""
    students = []
    for r in c.execute(f"""SELECT u.uid,u.name,u.class{contact_columns},
            COALESCE(a.best_total,0) AS best_total,COALESCE(a.rounds,0) AS rounds,
            COALESCE(l.balance,0) AS balance,COALESCE(v.watched,0) AS watched,
            COALESCE(t.attempts,0) AS attempts
        FROM users u
        LEFT JOIN (SELECT uid,SUM(best) AS best_total,COUNT(*) AS rounds FROM
            (SELECT uid,round,MAX(score) AS best FROM attempts GROUP BY uid,round) b GROUP BY uid) a ON u.uid=a.uid
        LEFT JOIN (SELECT uid,SUM(points) AS balance FROM ledger GROUP BY uid) l ON u.uid=l.uid
        LEFT JOIN (SELECT uid,COUNT(*) AS watched FROM ledger WHERE event IN
            ('video:media1','video:media2','video:media3','video:media4','video:media5') GROUP BY uid) v ON u.uid=v.uid
        LEFT JOIN (SELECT uid,COUNT(*) AS attempts FROM attempts GROUP BY uid) t ON u.uid=t.uid
        WHERE u.uid LIKE 'google:%' ORDER BY u.class,u.name,u.uid"""):
        row = {"Mã học sinh":_student_code(r["uid"]),"Họ tên":r["name"],"Lớp":r["class"],
               "Điểm thi cao nhất cộng dồn":r["best_total"],"Số vòng đã thi":r["rounds"],
               "Tổng lượt thi":r["attempts"],"Số dư điểm":r["balance"],"Video đã xem":r["watched"]}
        if include_contacts:
            row.update({"SĐT (hồ sơ)":r["phone"] or "", "Email (hồ sơ)":r["email"] or ""})
        students.append(row)
    attempts = []
    for r in c.execute(f"""SELECT u.uid,u.name,u.class,a.round,a.score,a.seconds,a.completed_at
            FROM attempts a JOIN users u ON a.uid=u.uid WHERE u.uid LIKE 'google:%'
            ORDER BY a.{c.order_column} DESC"""):
        attempts.append({"Mã học sinh":_student_code(r["uid"]),"Họ tên":r["name"],"Lớp":r["class"],
                         "Vòng":r["round"],"Điểm":r["score"],"Thời gian (giây)":r["seconds"],
                         "Thời điểm nộp":r["completed_at"] or ""})
    videos = []
    for r in c.execute("""SELECT u.uid,u.name,u.class,v.video_id,v.stamp
            FROM video_history v JOIN users u ON v.uid=u.uid WHERE u.uid LIKE 'google:%'
            ORDER BY v.stamp DESC,u.uid,v.video_id"""):
        videos.append({"Mã học sinh":_student_code(r["uid"]),"Họ tên":r["name"],"Lớp":r["class"],
                       "Video":r["video_id"],"Thời điểm hoàn thành":r["stamp"] or ""})
    return {"Học sinh":students,"Lượt thi":attempts,"Lịch sử video":videos}


_HEADERS = {
    "Học sinh":["Mã học sinh","Họ tên","Lớp","Điểm thi cao nhất cộng dồn","Số vòng đã thi","Tổng lượt thi","Số dư điểm","Video đã xem"],
    "Lượt thi":["Mã học sinh","Họ tên","Lớp","Vòng","Điểm","Thời gian (giây)","Thời điểm nộp"],
    "Lịch sử video":["Mã học sinh","Họ tên","Lớp","Video","Thời điểm hoàn thành"],
}


def make_xlsx(data, include_contacts=False):
    wb = Workbook()
    wb.remove(wb.active)
    for title, base_headers in _HEADERS.items():
        rows = data[title]
        headers = base_headers + (["SĐT (hồ sơ)","Email (hồ sơ)"] if title=="Học sinh" and include_contacts else [])
        ws = wb.create_sheet(title)
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(color="FFFFFF",bold=True)
            cell.fill = PatternFill("solid",fgColor="185B76")
        for row in rows:
            for col, header in enumerate(headers,1):
                value = row.get(header)
                cell = ws.cell(row=ws.max_row+1 if col==1 else ws.max_row, column=col)
                if isinstance(value, str):
                    # Force strings to remain strings, including values beginning with "=".
                    cell.value = ILLEGAL_CHARACTERS_RE.sub("",value)[:32767]
                    cell.data_type = "s"
                else:
                    cell.value = value
        ws.freeze_panes="A2"
        ws.auto_filter.ref=ws.dimensions
        for col, header in enumerate(headers,1):
            ws.column_dimensions[get_column_letter(col)].width=max(14,min(34,len(header)+4))
    out=BytesIO()
    wb.save(out)
    return out.getvalue()


def render_admin(st, db, auth, logged, config):
    st.title("ThenQuest · Quản trị")
    if st.button("Về trang học sinh"):
        st.query_params.pop("admin",None)
        st.rerun()
    if not admin_allowed(auth,logged,st.user if logged else {},config):
        st.warning("Chỉ tài khoản Google được ban tổ chức cấp quyền mới được xem dữ liệu.")
        if auth:
            if logged:
                if st.button("Đăng xuất / đổi tài khoản"):
                    st.logout()
            elif st.button("Đăng nhập Google"):
                st.login()
        return
    if st.button("Đăng xuất"):
        st.logout()
    st.caption("Chỉ dữ liệu tài khoản Google chính thức. Không bao gồm tài khoản demo.")
    include_contacts = st.checkbox("Hiển thị và đưa SĐT/email hồ sơ vào báo cáo (chỉ khi cần)",value=False)
    try:
        with db() as c:
            data=report_data(c, include_contacts)
    except Exception:
        st.error("Không thể tải báo cáo. Kiểm tra kết nối database trong cấu hình triển khai.")
        return
    cols=st.columns(3)
    cols[0].metric("Học sinh",len(data["Học sinh"]))
    cols[1].metric("Lượt thi",len(data["Lượt thi"]))
    cols[2].metric("Lịch sử video",len(data["Lịch sử video"]))
    st.download_button("Tải báo cáo Excel (.xlsx)",make_xlsx(data,include_contacts),
                       file_name="thenquest-bao-cao.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    for tab,(label,rows) in zip(st.tabs(list(data)),data.items()):
        with tab:
            if rows:
                st.dataframe(rows,hide_index=True,use_container_width=True)
            else:
                st.info("Chưa có dữ liệu chính thức.")
    st.caption("Báo cáo chỉ dành cho ban tổ chức; không chia sẻ tệp có dữ liệu cá nhân công khai.")
