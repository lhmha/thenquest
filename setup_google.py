"""Generate local secrets without exposing credentials in chat or shell history."""
import getpass, secrets, json
from pathlib import Path
from urllib.parse import urlparse
url=input('URL website (Enter = http://localhost:8501): ').strip().rstrip('/') or 'http://localhost:8501'
u=urlparse(url)
if not u.hostname or u.path or u.query or u.fragment or not (u.scheme=='https' or (u.scheme=='http' and u.hostname=='localhost')): raise SystemExit('URL không hợp lệ')
client=input('Google OAuth Client ID: ').strip()
secret=getpass.getpass('Google OAuth Client Secret: ').strip()
if not client.endswith('.apps.googleusercontent.com') or not secret: raise SystemExit('Thiếu thông tin Google OAuth hợp lệ')
p=Path(__file__).resolve().parent/'.streamlit'/'secrets.toml'
if p.exists(): raise SystemExit('secrets.toml đã tồn tại; hãy cập nhật thủ công để giữ cookie_secret.')
values={'redirect_uri':url+'/oauth2callback','cookie_secret':secrets.token_urlsafe(48),'client_id':client,'client_secret':secret,'server_metadata_url':'https://accounts.google.com/.well-known/openid-configuration'}
p.write_text('[auth]\n'+''.join(f'{k} = {json.dumps(v)}\n' for k,v in values.items()),encoding='utf-8');p.chmod(0o600)
print('Đã tạo secrets.toml. Không commit file này. Redirect URI:',values['redirect_uri'])
