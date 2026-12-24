import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

from openpyxl import load_workbook

from database import DatabaseConfig, db, initialize, record_attempt, award_video, rankings
from admin import admin_allowed, report_data, make_xlsx
from migrate_sqlite import import_sqlite

STUDENT = "google:test-student"
STAMP = "2026-12-01T07:30:00+07:00"


def insert_user(c, uid=STUDENT, name="Học sinh", cls="9A"):
    c.execute("INSERT INTO users(uid,name,class,phone,email) VALUES(?,?,?,?,?)",
              (uid,name,cls,"0123456789","demo@example.test"))


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        url=os.getenv("THEN_TEST_POSTGRES_URL","")
        if url:
            parsed=urlparse(url)
            if parsed.hostname not in ("127.0.0.1","localhost","::1") or parsed.path!="/thenquest_test":
                self.fail("Refusing to run tests on any database other than local thenquest_test.")
        self.config=DatabaseConfig(url=url,sqlite_path=str(Path(self.temp.name)/"test.db"))
        initialize(self.config)
        with db(self.config) as c:
            for table in ("attempts","ledger","video_history","gifts","users"):
                c.execute(f"DELETE FROM {table}")

    def test_batch_reads_and_connection_reuse(self):
        with db(self.config) as c:
            insert_user(c)
            profile,count=c.read_many([
                ("SELECT name FROM users WHERE uid=?",(STUDENT,)),
                ("SELECT COUNT(*) AS n FROM users",()),
            ])
            self.assertEqual(profile.fetchone()["name"],"Học sinh")
            self.assertEqual(count.fetchone()["n"],1)
        if self.config.postgres:
            # More checkouts than the pool capacity must reuse existing sessions.
            pids=set()
            for _ in range(10):
                with db(self.config) as c:
                    pids.add(c.execute("SELECT pg_backend_pid()").fetchone()[0])
            self.assertLessEqual(len(pids),5)

    def test_record_best_score_and_duplicate(self):
        with db(self.config) as c:
            insert_user(c)
        for token,score,delta in [("t1",40,40),("t2",70,30),("t3",50,0),("t2",70,0)]:
            with db(self.config) as c:
                self.assertEqual(record_attempt(c,STUDENT,token,1,score,60,["x"],STAMP),delta)
        with db(self.config) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],3)
            self.assertEqual(c.execute("SELECT SUM(points) FROM ledger").fetchone()[0],70)
            rows=rankings(c,STUDENT)
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]["score"],70)

    def test_concurrent_attempts(self):
        with db(self.config) as c:
            insert_user(c)
        def submit(args):
            token, score=args
            with db(self.config) as c:
                return record_attempt(c,STUDENT,token,2,score,30,["q"],STAMP)
        with ThreadPoolExecutor(max_workers=5) as executor:
            rewards=list(executor.map(submit,[(f"t{i}",score) for i,score in enumerate([55,95,30,80,100])]))
        self.assertEqual(sum(rewards),100)
        with db(self.config) as c:
            self.assertEqual(c.execute("SELECT SUM(points) FROM ledger").fetchone()[0],100)

    def test_video_and_admin_report(self):
        with db(self.config) as c:
            insert_user(c,name="=1+1")
            insert_user(c,"demo:guest")
            self.assertEqual(award_video(c,STUDENT,1),1)
            self.assertEqual(award_video(c,STUDENT,1),0)
            self.assertEqual(record_attempt(c,STUDENT,"a1",1,80,50,["q"],STAMP),80)
            self.assertEqual(record_attempt(c,"demo:guest","a2",1,100,99,["q"],STAMP),100)
        with db(self.config) as c:
            rows=report_data(c)
        self.assertEqual(len(rows["Học sinh"]),1)
        self.assertEqual(rows["Học sinh"][0]["Điểm thi cao nhất cộng dồn"],80)
        self.assertEqual(rows["Học sinh"][0]["Video đã xem"],1)
        self.assertEqual(rows["Học sinh"][0]["Số dư điểm"],180)
        self.assertNotIn("SĐT (hồ sơ)", rows["Học sinh"][0])
        self.assertEqual(len(rows["Lượt thi"]),1)
        self.assertEqual(len(rows["Lịch sử video"]),1)
        wb=load_workbook(BytesIO(make_xlsx(rows)))
        cell=wb["Học sinh"]["B2"]
        self.assertEqual(cell.data_type,"s")
        self.assertEqual(cell.value,"=1+1")
        with db(self.config) as c:
            rows=report_data(c,True)
        wb=load_workbook(BytesIO(make_xlsx(rows,True)))
        self.assertEqual(wb["Học sinh"]["I2"].value,"0123456789")

    def test_import_and_refuse_overwrite(self):
        source=DatabaseConfig(sqlite_path=str(Path(self.temp.name)/"legacy.db"))
        with db(source) as c:
            insert_user(c)
            record_attempt(c,STUDENT,"old",1,95,30,[1],STAMP)
            award_video(c,STUDENT,3)
            c.execute("INSERT INTO gifts(token,uid,gift,cost,stamp) VALUES(?,?,?,?,?)",("old-gift",STUDENT,"Sổ",30,STAMP))
        counts=import_sqlite(source.sqlite_path,self.config)
        self.assertEqual(counts,{"users":1,"attempts":1,"ledger":2,"gifts":1,"video_history":1})
        with db(self.config) as c:
            self.assertEqual(c.execute("SELECT score FROM attempts").fetchone()[0],95)
            self.assertEqual(c.execute("SELECT SUM(points) FROM ledger").fetchone()[0],195)
        with self.assertRaises(ValueError):
            import_sqlite(source.sqlite_path,self.config)
        with db(self.config) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],1)

    def test_import_failure_atomic(self):
        source=DatabaseConfig(sqlite_path=str(Path(self.temp.name)/"invalid.db"))
        with db(source) as c:
            insert_user(c)
        # Simulate a failed import after an official user row has already been inserted:
        # a destination constraint (added solely inside this test) rejects an imported attempt.
        with db(source) as c:
            record_attempt(c,STUDENT,"bad",1,10,0,[],STAMP)
        with db(self.config) as c:
            if c.postgres:
                c.execute("ALTER TABLE attempts ADD CONSTRAINT test_no_import CHECK (token <> 'bad')")
            else:
                c.execute("CREATE TRIGGER test_no_import BEFORE INSERT ON attempts WHEN NEW.token='bad' BEGIN SELECT RAISE(ABORT,'test'); END")
        try:
            with self.assertRaises(Exception):
                import_sqlite(source.sqlite_path,self.config)
            with db(self.config) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM users").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],0)
        finally:
            with db(self.config) as c:
                c.execute("ALTER TABLE attempts DROP CONSTRAINT test_no_import" if c.postgres else "DROP TRIGGER test_no_import")


class AuthTests(unittest.TestCase):
    def test_admin_claims(self):
        config={"emails":["admin@example.test"]}
        claims={"iss":"https://accounts.google.com","sub":"unique","email_verified":True,
                "email":"Admin@example.test","exp":2000}
        self.assertTrue(admin_allowed(True,True,claims,config,now=1000))
        for changes in ({"email_verified":False},{"exp":999},{"iss":"other"},{"email":"student@example.test"},{"sub":""}):
            self.assertFalse(admin_allowed(True,True,{**claims,**changes},config,now=1000))
        self.assertFalse(admin_allowed(False,True,claims,config,now=1000))
        self.assertFalse(admin_allowed(True,True,claims,{},now=1000))
        self.assertTrue(admin_allowed(True,True,claims,{"google_subjects":["unique"]},now=1000))

    def test_required_postgres_fails_closed(self):
        with self.assertRaises(ValueError):
            DatabaseConfig(require_postgres=True)

    def test_legacy_sqlite_migrates_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"old.db")
            c=sqlite3.connect(path)
            c.executescript("""
            CREATE TABLE users(uid TEXT PRIMARY KEY,name TEXT,class TEXT DEFAULT '');
            CREATE TABLE attempts(token TEXT PRIMARY KEY,uid TEXT,round INTEGER,score INTEGER,seconds INTEGER,ids TEXT);
            CREATE TABLE ledger(uid TEXT,event TEXT,points INTEGER,PRIMARY KEY(uid,event));
            INSERT INTO users VALUES('google:legacy','Legacy','9A');
            INSERT INTO attempts VALUES('legacy','google:legacy',1,100,25,'[]');
            """)
            c.close()
            config=DatabaseConfig(sqlite_path=path)
            with db(config) as c:
                self.assertEqual(c.execute("SELECT score FROM attempts").fetchone()[0],50)
                self.assertEqual(c.execute("SELECT email FROM users").fetchone()[0],"")
            with db(config) as c:
                self.assertEqual(c.execute("SELECT score FROM attempts").fetchone()[0],50)


if __name__=="__main__":
    unittest.main()
