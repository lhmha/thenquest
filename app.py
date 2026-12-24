"""ThenQuest Streamlit server; browser component renders the approved UI."""
import json, os, random, time, uuid, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from database import config_from, initialize, db as connect_db, record_attempt, award_video, rankings
from admin import render_admin
import streamlit as st
import streamlit.components.v1 as components
P=Path(__file__).resolve().parent
BANK={q['id']:q for q in json.loads((P/'questions.json').read_text(encoding='utf-8'))}
VIDEO_QUESTIONS=json.loads((P/'video_questions.json').read_text(encoding='utf-8'))
VIDEO_PROMPTS={video_id:dict(content,questions=[{k:v for k,v in q.items() if k!='answer'} for q in content['questions']]) for video_id,content in VIDEO_QUESTIONS.items()}
GIFTS={'Móc khóa thổ cẩm':300,'Sổ tay ThenQuest':1000,'Khuy cài áo ThenQuest':500}
OPEN=10
st.set_page_config(page_title='ThenQuest | Học điều hay, giữ bản sắc',page_icon='🎵',layout='wide',initial_sidebar_state='collapsed')
def secret_section(name):
 try:return dict(st.secrets.get(name,{}))
 except (FileNotFoundError,KeyError):return {}
 except Exception as exc:
  if exc.__class__.__name__=='StreamlitSecretNotFoundError':return {}
  raise ValueError('Invalid Streamlit secrets') from None

try:
 database_config=config_from(secret_section('database'),P/'thenquest.db')
except ValueError:
 st.error('Cấu hình database chưa hợp lệ. Vui lòng liên hệ ban tổ chức.')
 st.stop()

def db():
 return connect_db(database_config)

def period_rankings(c,uid):
 now=datetime.now(timezone(timedelta(hours=7)))
 day=now.replace(hour=0,minute=0,second=0,microsecond=0)
 week=day-timedelta(days=day.weekday())
 month=day.replace(day=1)
 next_month=(month.replace(day=28)+timedelta(days=4)).replace(day=1)
 result={};labels={}
 periods=[('week',week,week+timedelta(days=7)),('month',month,next_month),('previousWeek',week-timedelta(days=7),week),('previousMonth',(month-timedelta(days=1)).replace(day=1),month)]
 # One range query covers all four overlapping periods.
 all_attempts=c.execute("""SELECT a.uid,u.name,u.class,a.round,a.score,a.seconds,a.completed_at FROM attempts a JOIN users u ON u.uid=a.uid WHERE a.completed_at>=? AND a.completed_at<? AND u.uid LIKE 'google:%'""",(min(start for _,start,_ in periods).isoformat(timespec='seconds'),max(end for _,_,end in periods).isoformat(timespec='seconds'))).fetchall()
 for key,start,end in periods:
  labels[key]=start.strftime('%d/%m/%Y')+' – '+(end-timedelta(days=1)).strftime('%d/%m/%Y')
  first,last=start.isoformat(timespec='seconds'),end.isoformat(timespec='seconds')
  best={}
  for r in all_attempts:
   if not first<=r['completed_at']<last:continue
   k=(r['uid'],r['round']);v=dict(r)
   if k not in best or (-v['score'],v['seconds'],v['completed_at'])<(-best[k]['score'],best[k]['seconds'],best[k]['completed_at']):best[k]=v
  totals={};rows=[]
  for (u,n),v in best.items():
   rows.append(dict(name=v['name'],class_=v['class'],score=v['score'],round=n,seconds=v['seconds'],mine=u==uid,completedAt=v['completed_at'],tieKey=u))
   t=totals.setdefault(u,dict(name=v['name'],class_=v['class'],score=0,count=0,round=0,seconds=0,mine=u==uid,completedAt='',tieKey=u))
   t['score']+=v['score'];t['count']+=1;t['seconds']+=v['seconds'];t['completedAt']=max(t['completedAt'],v['completed_at'])
  rows+=list(totals.values())
  rows.sort(key=lambda v:(-v['score'],v['seconds'],v['completedAt'],v['tieKey']))
  for v in rows:
   v['class']=v.pop('class_');v.pop('tieKey')
  result[key]=rows
 return result,labels
# Session-local caches only: personal data and the current identity never
# enter a shared result cache. Writes still use the authoritative database.
PLAYER_TTL=15
RANK_TTL=20

def player_snapshot(c,uid,default_name):
 queries=[
  ('SELECT name,class,phone,email FROM users WHERE uid=?',(uid,)),
  (f'SELECT round,score,seconds FROM attempts WHERE uid=? ORDER BY {c.order_column}',(uid,)),
  (f'SELECT gift,cost,stamp FROM gifts WHERE uid=? ORDER BY {c.order_column} DESC',(uid,)),
  ('SELECT COALESCE(SUM(points),0) balance,COALESCE(SUM(CASE WHEN points>0 THEN points ELSE 0 END),0) total FROM ledger WHERE uid=?',(uid,)),
  (f"""SELECT l.event,l.points,COALESCE(h.stamp,'') stamp FROM ledger l LEFT JOIN video_history h ON h.uid=l.uid AND l.event=('video:media'||CAST(h.video_id AS TEXT)) WHERE l.uid=? AND (l.event LIKE 'video:%' OR l.event LIKE 'video-answer:%') ORDER BY l.{c.order_column} DESC""",(uid,)),
 ]
 profile,attempts,gifts,totals,video_rows=c.read_many(queries)
 user=profile.fetchone()
 if user is None:
  # Only create a user if no profile exists; avoid an INSERT on every rerun.
  c.execute('INSERT INTO users(uid,name) VALUES(?,?) ON CONFLICT(uid) DO NOTHING',(uid,default_name))
  user=c.execute(queries[0][0],queries[0][1]).fetchone()
 records=video_rows.fetchall()
 watched=[n for n in range(1,6) if any(r['event']==f'video:media{n}' for r in records)]
 history=[dict(video_id=int(r['event'].removeprefix('video:media')),points=r['points'],stamp=r['stamp']) for r in records if r['event'] in {f'video:media{n}' for n in range(1,6)}]
 amounts=totals.fetchone()
 return dict(user=dict(user),attempts=[dict(r) for r in attempts],gifts=[dict(r) for r in gifts],balance=amounts['balance'],total=amounts['total'],video=bool(watched) or any(r['event']=='video:crv' for r in records),watched=watched,history=history,answered=[r['event'].removeprefix('video-answer:') for r in records if r['event'].startswith('video-answer:')])

def invalidate_player():
 st.session_state.pop('_player_cache',None)

def invalidate_rankings():
 st.session_state.pop('_rank_cache',None)
 st.session_state.pop('_rank_error',None)

def fetch_rankings(c,uid,auth):
 ranks=rankings(c,uid)
 if os.getenv('THEN_SAMPLE_DATA','0' if auth or database_config.postgres else '1')=='1':
  for r in c.execute('SELECT name,class,SUM(score) score,COUNT(*) count FROM sample_results GROUP BY person,name,class'):
   ranks.append(dict(name=r['name']+' (Demo)',class_=r['class'],score=r['score'],count=r['count'],round=0,seconds=0,mine=False))
  for r in c.execute('SELECT name,class,round,score FROM sample_results'):
   ranks.append(dict(name=r['name']+' (Demo)',class_=r['class'],score=r['score'],round=r['round'],seconds=None,mine=False))
 for r in ranks:r['class']=r.pop('class_')
 period_ranks,period_labels=period_rankings(c,uid)
 return ranks,period_ranks,period_labels

try:
 cfg=st.secrets['auth']; auth=all(bool(cfg.get(k)) and not str(cfg[k]).startswith(('YOUR_', 'REPLACE_')) for k in ('client_id','client_secret','cookie_secret','redirect_uri')) and str(cfg['client_id']).endswith('.apps.googleusercontent.com') and 'YOUR-APP' not in str(cfg['redirect_uri'])
except Exception:auth=False
logged=bool(auth and st.user.is_logged_in and st.user.get('sub'))
if database_config.require_postgres and not auth:
 st.error('Chế độ chính thức yêu cầu Google OAuth được cấu hình.')
 st.stop()
if st.query_params.get('admin')=='1':
 try: admin_config=secret_section('admin')
 except ValueError: admin_config={}
 render_admin(st,db,auth,logged,admin_config)
 st.stop()
try:
 initialize(database_config)
except Exception:
 st.error('Không thể kết nối database. Vui lòng liên hệ ban tổ chức. Ứng dụng không chuyển sang database tạm thời.')
 st.stop()
st.markdown('''<style>[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stSidebar"], footer{display:none!important}.block-container{padding:0!important;max-width:100%!important}iframe{border:0!important;width:100%!important}.stApp{background:#edf7ff}</style>''',unsafe_allow_html=True)
if logged:
 uid='google:'+str(st.user.get('sub'));default_name=st.user.get('name','Học sinh')
else:
 uid=st.session_state.get('guest') if not auth else None;default_name='Học sinh demo'
# Identity and database changes clear cached personal data and unfinished attempts.
scope=(database_config,uid)
if st.session_state.get('_data_scope')!=scope:
 st.session_state.pop('quiz',None);st.session_state.pop('result',None)
 invalidate_player();invalidate_rankings()
 st.session_state['_data_scope']=scope

snapshot=dict(user=None,attempts=[],gifts=[],balance=0,total=0,video=False,watched=[],history=[],answered=[])
if uid:
 cached=st.session_state.get('_player_cache')
 if not cached or time.monotonic()-cached[0]>=PLAYER_TTL:
  try:
   with db() as c: snapshot=player_snapshot(c,uid,default_name)
  except Exception:
   st.error('Không thể tải dữ liệu tài khoản. Vui lòng tải lại trang.')
   st.stop()
  st.session_state['_player_cache']=(time.monotonic(),snapshot)
 else:snapshot=cached[1]
user=snapshot['user'];attempts=snapshot['attempts'];gifts=snapshot['gifts']
balance=snapshot['balance'];total=snapshot['total'];video=snapshot['video']
watched_videos=snapshot['watched'];video_history=snapshot['history'];answered_video_questions=snapshot['answered']
# The heavy leaderboard is loaded only on the ranking/rewards screen.
rank_cache=st.session_state.get('_rank_cache')
ranks,period_ranks,period_labels=rank_cache[2] if rank_cache else ([],{},{})

needs_profile=bool(logged and user and (not user['name'].strip() or not user['class'].strip()))
quiz=st.session_state.get('quiz');pubquiz=None
if quiz:pubquiz={**{k:v for k,v in quiz.items() if k!='ids'},'questions':[{k:v for k,v in BANK[i].items() if k!='answer'} for i in quiz['ids']]}
state=dict(name=user['name'] if user else 'Khách',logged=bool(uid),points=balance,total=total,attempts=attempts,gifts=gifts,ranks=ranks,periodRanks=period_ranks,periodLabels=period_labels,opened=OPEN,quiz=pubquiz,result=st.session_state.get('result'),video=video,watchedVideos=watched_videos,videoHistory=video_history,accountKey=uid,mode='streamlit',auth=auth,nextPage=st.session_state.pop('nextPage',None));state['class']=user['class'] if user else ''
state.update(ranksLoaded=bool(rank_cache),ranksUpdatedAt=rank_cache[1] if rank_cache else 0,rankError=st.session_state.get('_rank_error',''))
state.update(needsProfile=needs_profile,phone=(user['phone'] or '') if user else '',email=(user['email'] or '') if user else '',profileError=st.session_state.pop('profileError',''))
state.update(videoQuestions=VIDEO_PROMPTS,answeredVideoQuestions=answered_video_questions,videoAnswerResult=st.session_state.pop('videoAnswerResult',None))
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
 st.session_state.pop('guest',None);invalidate_player();invalidate_rankings();st.session_state.nextPage='home'
 if logged:st.logout()
 st.rerun()
if action=='rankings':
 # Public rankings remain available without signing in. Do not load contact data.
 cached=st.session_state.get('_rank_cache')
 if not cached or time.monotonic()-cached[0]>=RANK_TTL:
  try:
   with db() as c: data=fetch_rankings(c,uid,auth)
   st.session_state['_rank_cache']=(time.monotonic(),int(time.time()*1000),data)
   st.session_state.pop('_rank_error',None)
  except Exception:
   st.session_state['_rank_error']='Không thể tải bảng xếp hạng. Vui lòng thử lại.'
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
 invalidate_player();invalidate_rankings()
 if needs_profile:st.session_state.nextPage='home'
elif action=='start':
 n=int(event.get('round',0))
 if 1<=n<=OPEN:
  with db() as c:
   old=c.execute('SELECT round,ids FROM attempts WHERE uid=?',(uid,)).fetchall();num=sum(r['round']==n for r in old)
  seen=set(i for r in old for i in json.loads(r['ids']));fresh=list(set(BANK)-seen);ids=random.sample(sorted(seen),min(3,len(seen)));ids+=random.sample(fresh,min(20-len(ids),len(fresh)));ids+=random.sample(list(set(BANK)-set(ids)),20-len(ids));random.shuffle(ids)
  st.session_state.quiz=dict(round=n,ids=ids,token=uuid.uuid4().hex,attempt=num+1,deadline=int(time.time()*1000)+1200000);st.session_state.nextPage='quiz'
elif action=='submit' and quiz and event.get('token')==quiz['token']:
 # Answers graded against server-side source. Never trust client-provided score.
 answers=event.get('answers',{});expired=time.time()*1000>quiz['deadline']+15000
 if expired:answers={}
 score=5*sum(answers.get(str(j))==BANK[k]['answer'] for j,k in enumerate(quiz['ids']));seconds=min(1200,max(0,1200-int((quiz['deadline']-time.time()*1000)/1000)))
 with db() as c:
  delta=record_attempt(c,uid,quiz['token'],quiz['round'],score,seconds,quiz['ids'])
 invalidate_player();invalidate_rankings()
 st.session_state.result=dict(round=quiz['round'],score=score,delta=delta,review=[dict(BANK[k],chosen=answers.get(str(j))) for j,k in enumerate(quiz['ids'])]);st.session_state.pop('quiz',None);st.session_state.nextPage='result'
elif action=='video':
 # Browser playback completion is a convenience check, not fraud-proof proof of watching.
 video_id=event.get('videoId')
 if type(video_id) is not int or video_id not in range(1,6):st.stop()
 with db() as c:
  award_video(c,uid,video_id)
 invalidate_player()
elif action=='video_answer':
 video_id=event.get('videoId');question=event.get('question');choice=event.get('choice')
 if not all(type(value) is int for value in (video_id,question,choice)):st.stop()
 questions=VIDEO_QUESTIONS.get(str(video_id),{}).get('questions',[])
 if not 0<=question<len(questions) or not 0<=choice<len(questions[question]['options']):st.stop()
 key=f'{video_id}:{question}'
 with db() as c:
  correct=choice==questions[question]['answer']
  awarded=0
  if correct:
   awarded=100*c.execute('INSERT INTO ledger(uid,event,points) VALUES(?,?,?) ON CONFLICT(uid,event) DO NOTHING',(uid,f'video-answer:{key}',100)).rowcount
 if awarded:invalidate_player()
 st.session_state.videoAnswerResult=dict(key=key,correct=correct,awarded=awarded)
# Legacy redemption records remain readable; new redemptions are disabled.
st.rerun()

