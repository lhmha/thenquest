"""ThenQuest Streamlit server; browser component renders the approved UI."""
import json, os, random, sqlite3, time, uuid, re
from pathlib import Path
from contextlib import contextmanager
import streamlit as st
import streamlit.components.v1 as components
P=Path(__file__).resolve().parent
BANK={q['id']:q for q in json.loads((P/'questions.json').read_text(encoding='utf-8'))}
GIFTS={'Móc khóa thổ cẩm':300,'Sổ tay ThenQuest':1000,'Khuy cài áo ThenQuest':500}
OPEN=10
st.set_page_config(page_title='ThenQuest | Học điều hay, giữ bản sắc',page_icon='🎵',layout='wide',initial_sidebar_state='collapsed')
st.markdown('''<style>[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stSidebar"], footer{display:none!important}.block-container{padding:0!important;max-width:100%!important}iframe{border:0!important;width:100%!important}.stApp{background:#edf7ff}</style>''',unsafe_allow_html=True)
@contextmanager
def db():
 c=sqlite3.connect(os.getenv('THEN_DB',str(P/'thenquest.db')),timeout=20);c.row_factory=sqlite3.Row
 try:
  c.executescript('''CREATE TABLE IF NOT EXISTS users(uid TEXT PRIMARY KEY,name TEXT,class TEXT DEFAULT '');CREATE TABLE IF NOT EXISTS attempts(token TEXT PRIMARY KEY,uid TEXT,round INTEGER,score INTEGER,seconds INTEGER,ids TEXT);CREATE TABLE IF NOT EXISTS ledger(uid TEXT,event TEXT,points INTEGER,PRIMARY KEY(uid,event));CREATE TABLE IF NOT EXISTS gifts(token TEXT PRIMARY KEY,uid TEXT,gift TEXT,cost INTEGER,stamp TEXT);''')
  c.execute('CREATE TABLE IF NOT EXISTS migrations(name TEXT PRIMARY KEY)')
  c.execute('BEGIN IMMEDIATE')
  if c.execute("INSERT OR IGNORE INTO migrations VALUES('scoring_v2')").rowcount:
   c.execute('UPDATE attempts SET score=score/2')
   c.execute("UPDATE ledger SET points=100 WHERE event IN ('video:media1','video:media2','video:media3','video:media4','video:media5','video:crv') AND points=50")
  c.execute('CREATE TABLE IF NOT EXISTS video_history(uid TEXT, video_id INTEGER, stamp TEXT, PRIMARY KEY(uid,video_id))')
  c.execute('CREATE TABLE IF NOT EXISTS sample_results(person INTEGER,name TEXT,class TEXT,round INTEGER,score INTEGER,PRIMARY KEY(person,round))')
  if c.execute("INSERT OR IGNORE INTO migrations VALUES('sample_leaderboard_v1')").rowcount:
   sample_names=[('Phan Hoàng Long','9A'),('Phan Hoàng Lâm','9B'),('Mỹ Hạ','9C')]
   sample_scores=[[100,95,75],[85,90,100],[95,75,85],[70,100,90],[90,85,95],[100,80,65],[75,65,100],[85,95,80],[95,90,85],[90,85,95]]
   c.executemany('INSERT OR REPLACE INTO sample_results VALUES(?,?,?,?,?)',[(j,name,cls,n,sc[j]) for j,(name,cls) in enumerate(sample_names) for n,sc in enumerate(sample_scores,1)])
  if c.execute("INSERT OR IGNORE INTO migrations VALUES('profile_fields_v1')").rowcount:
   cols={r[1] for r in c.execute('PRAGMA table_info(users)')}
   for col in ('phone','email'):
    if col not in cols:c.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")
  c.commit()
  yield c;c.commit()
 except: c.rollback();raise
 finally:c.close()
def points(c,u):return c.execute('SELECT COALESCE(SUM(points),0) FROM ledger WHERE uid=?',(u,)).fetchone()[0]
try:
 cfg=st.secrets['auth']; auth=all(bool(cfg.get(k)) and not str(cfg[k]).startswith(('YOUR_', 'REPLACE_')) for k in ('client_id','client_secret','cookie_secret','redirect_uri')) and str(cfg['client_id']).endswith('.apps.googleusercontent.com') and 'YOUR-APP' not in str(cfg['redirect_uri'])
except Exception:auth=False
logged=auth and st.user.is_logged_in
if logged:
 uid='google:'+str(st.user.get('sub'));default_name=st.user.get('name','Học sinh')
else:
 uid=st.session_state.get('guest');default_name='Học sinh demo'
if uid:
 with db() as c:c.execute('INSERT OR IGNORE INTO users(uid,name) VALUES(?,?)',(uid,default_name))
# Google identity changes clear any unfinished attempt from a different identity.
if st.session_state.get('last_uid')!=uid:
 st.session_state.pop('quiz',None);st.session_state.pop('result',None);st.session_state.last_uid=uid
with db() as c:
 user=c.execute('SELECT name,class,phone,email FROM users WHERE uid=?',(uid,)).fetchone() if uid else None
 attempts=[dict(r) for r in c.execute('SELECT round,score,seconds FROM attempts WHERE uid=? ORDER BY rowid',(uid,))] if uid else []
 gifts=[dict(r) for r in c.execute('SELECT gift,cost,stamp FROM gifts WHERE uid=? ORDER BY rowid DESC',(uid,))] if uid else []
 balance=points(c,uid) if uid else 0
 total=c.execute('SELECT COALESCE(SUM(points),0) FROM ledger WHERE uid=? AND points>0',(uid,)).fetchone()[0] if uid else 0
 video_events={r[0] for r in c.execute("SELECT event FROM ledger WHERE uid=? AND event LIKE 'video:%'",(uid,))} if uid else set()
 watched_videos=[n for n in range(1,6) if f'video:media{n}' in video_events]
 video_history=[dict(r) for r in c.execute("SELECT CAST(substr(l.event,12) AS INTEGER) video_id,l.points,COALESCE(h.stamp,'') stamp FROM ledger l LEFT JOIN video_history h ON h.uid=l.uid AND h.video_id=CAST(substr(l.event,12) AS INTEGER) WHERE l.uid=? AND l.event IN ('video:media1','video:media2','video:media3','video:media4','video:media5') ORDER BY l.rowid DESC",(uid,))] if uid else []
 video=bool(watched_videos) or 'video:crv' in video_events
 ranks=[]
 # Exclude anonymous demo accounts from the official leaderboard.
 for r in c.execute('''SELECT u.uid,u.name,u.class, SUM(b.score) score,COUNT(*) count FROM users u JOIN (SELECT uid,round,MAX(score) score FROM attempts GROUP BY uid,round) b ON b.uid=u.uid WHERE u.uid LIKE 'google:%' OR u.uid=? GROUP BY u.uid''',(uid,)):
  ranks.append(dict(name=r['name'],class_=r['class'],score=r['score'],count=r['count'],round=0,seconds=0,mine=r['uid']==uid))
 for r in c.execute('''SELECT u.uid,u.name,u.class,a.round,a.score,MIN(a.seconds) seconds FROM attempts a JOIN users u ON a.uid=u.uid JOIN (SELECT uid,round,MAX(score) best FROM attempts GROUP BY uid,round) b ON b.uid=a.uid AND b.round=a.round AND b.best=a.score WHERE u.uid LIKE 'google:%' OR u.uid=? GROUP BY a.uid,a.round''',(uid,)):
  ranks.append(dict(name=r['name'],class_=r['class'],score=r['score'],round=r['round'],seconds=r['seconds'],mine=r['uid']==uid))
 if os.getenv('THEN_SAMPLE_DATA','1')=='1':
  for r in c.execute('SELECT name,class,SUM(score) score,COUNT(*) count FROM sample_results GROUP BY person'):
   ranks.append(dict(name=r['name']+' (Demo)',class_=r['class'],score=r['score'],count=r['count'],round=0,seconds=0,mine=False))
  for r in c.execute('SELECT name,class,round,score FROM sample_results'):
   ranks.append(dict(name=r['name']+' (Demo)',class_=r['class'],score=r['score'],round=r['round'],seconds=None,mine=False))
 for r in ranks:r['class']=r.pop('class_')
needs_profile=bool(logged and user and (not user['name'].strip() or not user['class'].strip()))
quiz=st.session_state.get('quiz');pubquiz=None
if quiz:pubquiz={**{k:v for k,v in quiz.items() if k!='ids'},'questions':[{k:v for k,v in BANK[i].items() if k!='answer'} for i in quiz['ids']]}
state=dict(name=user['name'] if user else 'Khách',logged=bool(uid),points=balance,total=total,attempts=attempts,gifts=gifts,ranks=ranks,opened=OPEN,quiz=pubquiz,result=st.session_state.get('result'),video=video,watchedVideos=watched_videos,videoHistory=video_history,accountKey=uid,mode='streamlit',auth=auth,nextPage=st.session_state.pop('nextPage',None));state['class']=user['class'] if user else ''
state.update(needsProfile=needs_profile,phone=(user['phone'] or '') if user else '',email=(user['email'] or '') if user else '',profileError=st.session_state.pop('profileError',''))
state['introWide']=(P/'frontend'/'assets'/'intro-wide.webp').is_file()
component=components.declare_component('thenquest_ui',path=str(P/'frontend'))
event=component(state=state,key='thenquest',default=None)
if not event or event.get('nonce')==st.session_state.get('last_event'):st.stop()
st.session_state.last_event=event.get('nonce');action=event.get('action')
if action=='login':
 if auth:st.login() # Google OIDC; first login creates user using verified Google subject.
 else:st.warning('Google OAuth chưa cấu hình. Dùng chế độ demo để trải nghiệm.')
 st.stop()
if action=='guest' and not auth:
 st.session_state.guest='demo:'+uuid.uuid4().hex;st.session_state.nextPage='home';st.rerun()
if action=='logout':
 st.session_state.pop('guest',None);st.session_state.nextPage='home'
 if logged:st.logout()
 st.rerun()
if not uid:st.stop()
if needs_profile and action!='profile':st.stop()
if action=='profile':
 name=str(event.get('name','')).strip()[:60];cls=str(event.get('class','')).strip()[:20]
 phone=str(event.get('phone','')).strip()[:30];email=str(event.get('email','')).strip()[:254]
 error='' if name and cls else 'Vui lòng nhập họ tên và lớp.'
 if not error and email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email):error='Email không hợp lệ.'
 if not error and phone and not re.fullmatch(r'[+0-9 ()\-]{7,30}',phone):error='Số điện thoại không hợp lệ.'
 if error:st.session_state.profileError=error;st.rerun()
 with db() as c:c.execute('UPDATE users SET name=?,class=?,phone=?,email=? WHERE uid=?',(name,cls,phone,email,uid))
 if needs_profile:st.session_state.nextPage='home'
elif action=='start':
 n=int(event.get('round',0))
 if 1<=n<=OPEN:
  with db() as c:
   old=c.execute('SELECT ids FROM attempts WHERE uid=?',(uid,)).fetchall();num=c.execute('SELECT COUNT(*) FROM attempts WHERE uid=? AND round=?',(uid,n)).fetchone()[0]
  seen=set(i for r in old for i in json.loads(r[0]));fresh=list(set(BANK)-seen);ids=random.sample(sorted(seen),min(3,len(seen)));ids+=random.sample(fresh,min(20-len(ids),len(fresh)));ids+=random.sample(list(set(BANK)-set(ids)),20-len(ids));random.shuffle(ids)
  st.session_state.quiz=dict(round=n,ids=ids,token=uuid.uuid4().hex,attempt=num+1,deadline=int(time.time()*1000)+1200000);st.session_state.nextPage='quiz'
elif action=='submit' and quiz and event.get('token')==quiz['token']:
 # Answers graded against server-side source. Never trust client-provided score.
 answers=event.get('answers',{});expired=time.time()*1000>quiz['deadline']+15000
 if expired:answers={}
 score=5*sum(answers.get(str(j))==BANK[k]['answer'] for j,k in enumerate(quiz['ids']));seconds=min(1200,max(0,1200-int((quiz['deadline']-time.time()*1000)/1000)))
 with db() as c:
  c.execute('BEGIN IMMEDIATE');best=c.execute('SELECT COALESCE(MAX(score),0) FROM attempts WHERE uid=? AND round=?',(uid,quiz['round'])).fetchone()[0];delta=max(0,score-best)
  cur=c.execute('INSERT OR IGNORE INTO attempts VALUES(?,?,?,?,?,?)',(quiz['token'],uid,quiz['round'],score,seconds,json.dumps(quiz['ids'])))
  if cur.rowcount:c.execute('INSERT INTO ledger VALUES(?,?,?)',(uid,'attempt:'+quiz['token'],delta))
  else:delta=0
 st.session_state.result=dict(round=quiz['round'],score=score,delta=delta,review=[dict(BANK[k],chosen=answers.get(str(j))) for j,k in enumerate(quiz['ids'])]);st.session_state.pop('quiz',None);st.session_state.nextPage='result'
elif action=='video':
 # Browser playback completion is a convenience check, not fraud-proof proof of watching.
 video_id=event.get('videoId')
 if type(video_id) is not int or video_id not in range(1,6):st.stop()
 with db() as c:
  cur=c.execute('INSERT OR IGNORE INTO ledger VALUES(?,?,?)',(uid,f'video:media{video_id}',100))
  if cur.rowcount:c.execute("INSERT OR IGNORE INTO video_history VALUES(?,?,datetime('now','+7 hours'))",(uid,video_id))
elif action=='redeem' and event.get('gift') in GIFTS:
 gift=event['gift'];cost=GIFTS[gift]
 with db() as c:
  c.execute('BEGIN IMMEDIATE')
  if points(c,uid)>=cost:
   token=uuid.uuid4().hex;c.execute('INSERT INTO ledger VALUES(?,?,?)',(uid,'gift:'+token,-cost));c.execute('INSERT INTO gifts VALUES(?,?,?,?,?)',(token,uid,gift,cost,time.strftime('%d/%m/%Y')))
st.rerun()
