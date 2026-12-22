#!/usr/bin/env python3
"""네이버 입점 검수실 — 녹음 PC에서 도는 작은 웹 서버 (파이썬 기본 기능만 사용)

  python3 naver_review.py            서버 실행 (127.0.0.1:8091, nginx 가 /naver/ 로 연결)
  python3 naver_review.py password   TF 공용 비밀번호 정하기 / 바꾸기 (바꾸면 모두 다시 로그인)

자료: ~/naver-review/review.db   매일 사본: ~/naver-review/backup/ (최근 14개)
기사마다 판 번호를 두어, 두 사람이 같은 기사를 고치면 먼저 저장한 쪽을 덮어쓰지 않는다.
"""
import getpass
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("NAVER_REVIEW_HOME") or os.path.join(os.path.expanduser("~"), "naver-review")
PORT = int(os.environ.get("NAVER_REVIEW_PORT") or 8091)
DB, AUTH, BK = (os.path.join(HOME, x) for x in ("review.db", "auth.json", "backup"))
MAX_BODY = 60 * 1024 * 1024
DAYS = 14                     # 로그인 유지
FILES = {"": ("index.html", "text/html; charset=utf-8"), "xlsx.full.min.js": ("xlsx.full.min.js", "text/javascript"),
         "words.txt": ("words.txt", "text/plain; charset=utf-8")}
LOCK = threading.Lock()
FAILS = {}


# ------------------------------------------------------------ 비밀번호
def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 300_000).hex()


def set_password():
    while True:
        a = getpass.getpass("검수실 비밀번호 (8자 이상): ")
        if len(a) < 8:
            print("8자 이상으로 정해 주세요.")
        elif a != getpass.getpass("한 번 더: "):
            print("두 번 넣은 값이 다릅니다.")
        else:
            break
    write_auth(a)
    print("비밀번호를 정했습니다.")


def write_auth(pw):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    salt = secrets.token_hex(16)
    fd = os.open(AUTH + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"salt": salt, "hash": pw_hash(pw, salt), "secret": secrets.token_hex(32)}, f)
    os.replace(AUTH + ".tmp", AUTH)


def auth():
    with open(AUTH) as f:
        return json.load(f)


def sign(exp):
    return hmac.new(bytes.fromhex(auth()["secret"]), str(exp).encode(), "sha256").hexdigest()


def logged_in(cookie):
    m = re.search(r"(?:^|;\s*)nrv=(\d{1,12})\.([0-9a-f]{64})(?:;|$)", cookie or "")
    try:
        return bool(m) and int(m[1]) > time.time() and hmac.compare_digest(m[2], sign(int(m[1])))
    except (OSError, ValueError, KeyError):
        return False


# ------------------------------------------------------------ 자료
def connect():
    c = sqlite3.connect(DB, timeout=20)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    os.makedirs(BK, mode=0o700, exist_ok=True)
    os.chmod(HOME, 0o700)
    c = connect()
    c.executescript("""
      CREATE TABLE IF NOT EXISTS art(id TEXT PRIMARY KEY, ver INT NOT NULL, data TEXT);
      CREATE INDEX IF NOT EXISTS art_ver ON art(ver);
      CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, ver INT NOT NULL, v TEXT);
      CREATE TABLE IF NOT EXISTS hist(id TEXT, ver INT, at INT, who TEXT, data TEXT);
      CREATE INDEX IF NOT EXISTS hist_id ON hist(id, at);
      CREATE TABLE IF NOT EXISTS seq(n INT);""")
    if not c.execute("SELECT 1 FROM seq").fetchone():
        c.execute("INSERT INTO seq VALUES(0)")
    c.commit()
    c.close()


def row(r):
    return {"id": r[0], "ver": r[1], "data": json.loads(r[2]) if r[2] else None}


def state(since):
    c = connect()
    try:
        c.execute("BEGIN")
        rev = c.execute("SELECT n FROM seq").fetchone()[0]
        if since > rev:            # 사본으로 되돌린 뒤: 처음부터 다시 받게 한다
            return {"rev": rev, "reload": True, "arts": [], "meta": {}}
        arts = [row(r) for r in c.execute("SELECT id,ver,data FROM art WHERE ver>? ORDER BY rowid", (since,))]
        meta = {k: json.loads(v) for k, v in c.execute("SELECT k,v FROM meta WHERE ver>?", (since,))}
        return {"rev": rev, "arts": arts, "meta": meta}
    finally:
        c.close()


def store(req):
    arts, meta, who = req.get("arts") or [], req.get("meta") or {}, str(req.get("who") or "")[:40]
    if not isinstance(arts, list) or not isinstance(meta, dict):
        raise ValueError("형식 오류")
    now, ok, bad = int(time.time()), [], []
    with LOCK:
        c = connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            rev = c.execute("SELECT n FROM seq").fetchone()[0] + 1
            for a in arts:
                i, base, data = a["id"], int(a["base"]), a["data"]
                if not isinstance(i, str) or not i or len(i) > 200 or not (data is None or isinstance(data, dict) and data.get("id") == i):
                    raise ValueError("형식 오류")
                cur = c.execute("SELECT id,ver,data FROM art WHERE id=?", (i,)).fetchone()
                if cur and cur[1] != base and not (cur[2] is None and base == 0):
                    bad.append(row(cur))
                    continue
                if cur and cur[2]:         # 고치기 전 판을 남긴다 (같은 사람이 이어서 고치면 10분에 한 번)
                    last = c.execute("SELECT at,who FROM hist WHERE id=? ORDER BY at DESC LIMIT 1", (i,)).fetchone()
                    if data is None or not last or last[1] != who or now - last[0] > 600:
                        c.execute("INSERT INTO hist VALUES(?,?,?,?,?)", (i, cur[1], now, who, cur[2]))
                text = None if data is None else json.dumps(data, ensure_ascii=False)
                c.execute("INSERT INTO art VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET ver=excluded.ver,data=excluded.data", (i, rev, text))
                ok.append(i)
            for k, v in meta.items():
                if not re.fullmatch(r"(set|score|docs|chk|plan)\.[A-Za-z0-9]{1,20}", k):
                    raise ValueError("형식 오류")
                c.execute("INSERT INTO meta VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET ver=excluded.ver,v=excluded.v",
                          (k, rev, json.dumps(v, ensure_ascii=False)))
            c.execute("UPDATE seq SET n=?", (rev,))
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()
    return {"ver": rev, "ok": ok, "conflict": bad}


def backup_loop():
    while True:
        try:
            out = os.path.join(BK, time.strftime("review_%Y%m%d.db"))
            if not os.path.exists(out):
                a, b = connect(), sqlite3.connect(out + ".tmp")
                a.backup(b)
                b.close()
                a.close()
                os.replace(out + ".tmp", out)
                for f in sorted(glob.glob(os.path.join(BK, "review_*.db")))[:-14]:
                    os.remove(f)
        except Exception as exc:
            print("백업 실패:", exc, flush=True)
        time.sleep(1800)


def watch_loop():
    """저장소가 업데이트되면(git pull) 스스로 다시 시작 — systemd 가 다시 켠다"""
    me = os.path.abspath(__file__)
    t = os.path.getmtime(me)
    while True:
        time.sleep(30)
        try:
            if os.path.getmtime(me) != t:
                with LOCK:
                    os._exit(3)
        except OSError:
            pass


# ------------------------------------------------------------ 웹
class H(BaseHTTPRequestHandler):
    server_version = "naver-review"
    timeout = 60

    def log_message(self, *a):
        pass

    def out(self, code, body, kind="application/json; charset=utf-8", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-cache"),
                     ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path, _, q = self.path.partition("?")
        name = path.lstrip("/")
        if name in FILES:
            f, kind = FILES[name]
            with open(os.path.join(HERE, f), "rb") as h:
                return self.out(200, h.read(), kind)
        if name == "api/state":
            if not logged_in(self.headers.get("Cookie")):
                return self.out(401, {"app": "naver-review", "error": "로그인"})
            m = re.search(r"(?:^|&)since=(\d{1,12})(?:&|$)", q)
            return self.out(200, {"app": "naver-review", **state(int(m[1]) if m else 0)})
        self.out(404, {"error": "없는 주소"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 < n <= MAX_BODY or self.headers.get("X-Naver-Review") != "1":
            self.close_connection = True
            return self.out(400, {"error": "잘못된 요청"})
        if self.path != "/api/login" and not logged_in(self.headers.get("Cookie")):
            self.close_connection = True
            return self.out(401, {"error": "로그인"})
        if self.path == "/api/login" and n > 4096:
            self.close_connection = True
            return self.out(400, {"error": "잘못된 요청"})
        try:
            req = json.loads(self.rfile.read(n))
            if self.path == "/api/login":
                return self.login(str(req.get("password") or ""))
            if self.path == "/api/save":
                return self.out(200, store(req))
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.out(400, {"error": "잘못된 요청"})
        except (OSError, sqlite3.Error) as exc:
            print("저장 오류:", exc, flush=True)
            return self.out(500, {"error": "서버 오류"})
        self.out(404, {"error": "없는 주소"})

    def login(self, pw):
        ip, now = self.headers.get("X-Real-IP") or self.client_address[0], time.time()
        with LOCK:
            rec = [t for t in FAILS.get(ip, []) if now - t < 600]
            FAILS[ip] = rec
            if len(rec) >= 10:
                return self.out(429, {"error": "여러 번 틀렸습니다. 10분 뒤에 다시 해 주세요."})
            rec.append(now)
        a = auth()
        if not hmac.compare_digest(pw_hash(pw, a["salt"]), a["hash"]):
            return self.out(403, {"error": "비밀번호가 다릅니다."})
        with LOCK:
            FAILS.pop(ip, None)
        exp = int(now) + DAYS * 86400
        self.out(200, {"ok": True}, extra=[("Set-Cookie", f"nrv={exp}.{sign(exp)}; Path=/naver/; Max-Age={DAYS * 86400}; HttpOnly; SameSite=Strict")])


if __name__ == "__main__":
    if sys.argv[1:] == ["password"]:
        set_password()
        sys.exit()
    if not os.path.exists(AUTH):
        sys.exit("비밀번호가 없습니다: python3 naver_review.py password")
    init_db()
    for fn in (backup_loop, watch_loop):
        threading.Thread(target=fn, daemon=True).start()
    print(f"검수실 시작 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
