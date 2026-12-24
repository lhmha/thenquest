"""Exercise the Streamlit server event flow without making live OAuth requests."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from urllib.parse import urlparse
from database import DatabaseConfig, db


APP=Path(__file__).resolve().parents[1]/"app.py"


class Interrupted(Exception):
    pass


class State(dict):
    __getattr__=dict.__getitem__
    __setattr__=dict.__setitem__


class FakeStreamlit(types.ModuleType):
    def __init__(self):
        super().__init__("streamlit")
        self.session_state=State()
        self.query_params={}
        self.secrets={"auth":{"client_id":"fake.apps.googleusercontent.com","client_secret":"test-only",
                              "cookie_secret":"test-only","redirect_uri":"https://example.test/oauth2callback"}}
        self.user=State(is_logged_in=True,sub="integration-test-user",name="Test account")
        self.next_event=None
        self.state=None

    def set_page_config(self,**kwargs):pass
    def markdown(self,*args,**kwargs):pass
    def error(self,message):raise AssertionError(message)
    def stop(self):raise Interrupted()
    def rerun(self):raise Interrupted()


class AppIntegrationTests(unittest.TestCase):
    def test_profile_quiz_result_and_video(self):
        with tempfile.TemporaryDirectory() as root:
            url=os.getenv("THEN_TEST_POSTGRES_URL","")
            if url:
                parsed=urlparse(url)
                self.assertIn(parsed.hostname,("127.0.0.1","localhost","::1"))
                self.assertEqual(parsed.path,"/thenquest_test")
            target=DatabaseConfig(url=url,sqlite_path=str(Path(root)/"flow.db"))
            with db(target) as c:
                for table in ("attempts","ledger","video_history","gifts","users"):
                    c.execute(f"DELETE FROM {table}")
            st=FakeStreamlit()
            def component(*args,**kwargs):
                def render(**kwargs):
                    st.state=kwargs["state"]
                    return st.next_event
                return render
            comps=types.ModuleType("streamlit.components")
            v1=types.ModuleType("streamlit.components.v1")
            v1.declare_component=component
            st.components=comps
            comps.v1=v1
            bank={q["id"]:q for q in json.loads((APP.parent/"questions.json").read_text(encoding="utf-8"))}
            def send(action=None,**values):
                st.next_event={"action":action,"nonce":str(send.n),**values} if action else None
                send.n+=1
                try:
                    runpy.run_path(str(APP),run_name="__main__")
                except Interrupted:
                    pass
                return st.state
            send.n=0
            with patch.dict(sys.modules,{"streamlit":st,"streamlit.components":comps,"streamlit.components.v1":v1}), patch.dict(os.environ,{
                "THEN_DB":target.sqlite_path,"THEN_DATABASE_URL":url,"THEN_REQUIRE_POSTGRES":"0","THEN_SAMPLE_DATA":"0"
            }):
                state=send()
                self.assertTrue(state["logged"])
                self.assertTrue(state["needsProfile"])
                send("profile",name="Test Student",**{"class":"9A"},phone="",email="")
                self.assertFalse(send()["needsProfile"])
                send("start",round=1)
                quiz=st.session_state.quiz
                answers={str(j):bank[k]["answer"] for j,k in enumerate(quiz["ids"])}
                public=send()["quiz"]
                self.assertEqual(len(public["questions"]),20)
                self.assertTrue(all("answer" not in q for q in public["questions"]))
                send("submit",token=quiz["token"],answers=answers)
                state=send()
                self.assertEqual(state["points"],100)
                self.assertEqual(state["attempts"][0]["score"],100)
                self.assertEqual(len(state["ranks"]),2)
                self.assertTrue(any(row["score"]==100 for row in state["periodRanks"]["week"]))
                send("video",videoId=1)
                send("video",videoId=1)
                state=send()
                self.assertEqual(state["points"],200)
                self.assertEqual(state["watchedVideos"],[1])
                self.assertEqual(state["videoHistory"][0]["video_id"],1)


if __name__=="__main__":
    unittest.main()
