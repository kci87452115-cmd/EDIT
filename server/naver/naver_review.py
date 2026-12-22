#!/usr/bin/env python3
"""네이버 입점 검수실 — 녹음 PC에서 도는 작은 웹 서버 (파이썬 기본 기능만 사용)

  python3 naver_review.py            서버 실행 (127.0.0.1:8091, nginx 가 /naver/ 로 연결)
  python3 naver_review.py admin [이름]   사이트 관리자 만들기 / 비밀번호 다시 정하기 (나머지는 웹에서 추가)

자료: ~/naver-review/review.db   매일 사본: ~/naver-review/backup/ (최근 14개)
기사마다 판 번호를 두어, 두 사람이 같은 기사를 고치면 먼저 저장한 쪽을 덮어쓰지 않는다.
"""
import base64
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


# ------------------------------------------------------------ 계정
# auth.json = {"secret", "users": {이름: {role, salt, hash, on, ver, tmp, last}}}
# role: site 사이트 관리자(계정만, 기사는 보기만) · admin 프로젝트 관리자(기사·설정·제출, 검수자 계정) · review 검수자
# 예전 설치는 {"secret", "salt", "hash"} 공용 비밀번호 하나. 관리자를 만들면 그때부터 계정 방식으로 바뀐다.
NAME = re.compile(r"[0-9A-Za-z가-힣][0-9A-Za-z가-힣 ._-]{0,19}")
CAN = {"site": ("site", "admin", "review"), "admin": ("review",)}      # 누가 어떤 계정을 다룰 수 있나
INIT = "12345678"                          # 검수자의 초기 비밀번호 (처음 들어올 때 반드시 바꾼다). 관리자 계정에는 쓰지 않는다
ABC = "abcdefghjkmnpqrstuvwxyz23456789"          # 헷갈리는 글자(i, l, o, 0, 1)는 뺀다
AUTH_LOCK = threading.RLock()


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 300_000).hex()


def new_pw(pw):
    salt = secrets.token_hex(16)
    return {"salt": salt, "hash": pw_hash(pw, salt)}


def auth():
    with open(AUTH, encoding="utf-8") as f:
        d = json.load(f)
    us = d.get("users")
    if us and not any(u["role"] == "site" for u in us.values()):      # 권한을 나누기 전에 만든 첫 관리자
        next((u for u in us.values() if u["role"] == "admin"), next(iter(us.values())))["role"] = "site"
    return d


def write_auth(d):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    fd = os.open(AUTH + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(AUTH + ".tmp", AUTH)


def make_admin(name, pw):
    with AUTH_LOCK:
        try:
            d = auth()
        except (OSError, ValueError):
            d = {}
        first = "users" not in d
        d = {"secret": secrets.token_hex(32) if first or "secret" not in d else d["secret"], "users": d.get("users", {})}
        old = d["users"].get(name, {})
        d["users"][name] = {"role": "site", "on": True, "ver": old.get("ver", 0) + 1, "tmp": False, "last": old.get("last", 0), **new_pw(pw)}
        write_auth(d)


def ask(prompt, secret=False):
    """터미널에서 한 줄 받기. 한글을 지우다 글자 조각이 남아도 멈추지 않고 다시 묻는다"""
    while True:
        try:
            return getpass.getpass(prompt) if secret else input(prompt).strip()
        except UnicodeDecodeError:
            print("글자가 깨졌습니다. 다시 적어 주세요.")


def ask_admin(name=""):
    try:                                       # 지우기(Backspace)가 한글 한 글자씩 지우게
        import termios
        st = termios.tcgetattr(0)
        st[0] |= getattr(termios, "IUTF8", 0o40000)
        termios.tcsetattr(0, termios.TCSANOW, st)
        import readline  # noqa: F401
    except (ImportError, OSError, termios.error):
        pass
    name = name.strip()
    while not NAME.fullmatch(name):
        if name:
            print("한글, 영문, 숫자로 20자까지 적어 주세요. (ㄱ, ㅏ처럼 낱자만 남은 글자는 안 됩니다)")
        name = ask("사이트 관리자 이름: ")
    while True:
        a = ask(f"'{name}' 비밀번호 (8자 이상, 화면에 안 보임): ", True)
        if len(a) < 8:
            print("8자 이상으로 정해 주세요.")
        elif a != ask("한 번 더: ", True):
            print("두 번 넣은 값이 다릅니다.")
        else:
            break
    make_admin(name, a)
    print(f"사이트 관리자 '{name}' 계정을 만들었습니다. 프로젝트 관리자와 검수자는 웹의 '관리' 메뉴에서 추가하세요.")


def token(d, name, exp):
    u = d["users"][name]["ver"] if "users" in d else 0
    body = base64.urlsafe_b64encode(json.dumps([name, exp, u], ensure_ascii=False).encode()).decode().rstrip("=")
    return body + "." + hmac.new(bytes.fromhex(d["secret"]), body.encode(), "sha256").hexdigest()


def session(cookie):
    """로그인한 사람 {"name", "role", "tmp"} 또는 None. role: site, admin, review 또는 shared(예전 공용 비밀번호)"""
    m = re.search(r"(?:^|;\s*)nrv=([A-Za-z0-9_-]{4,400})\.([0-9a-f]{64})(?:;|$)", cookie or "")
    if not m:
        return None
    try:
        d = auth()
        if not hmac.compare_digest(m[2], hmac.new(bytes.fromhex(d["secret"]), m[1].encode(), "sha256").hexdigest()):
            return None
        name, exp, ver = json.loads(base64.urlsafe_b64decode(m[1] + "=" * (-len(m[1]) % 4)))
        if exp < time.time():
            return None
        if "users" not in d:
            return {"name": "", "role": "shared", "tmp": False}
        u = d["users"].get(name)
        return {"name": name, "role": u["role"], "tmp": u["tmp"]} if u and u["on"] and u["ver"] == ver else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def mode():
    try:
        return "users" if "users" in auth() else "shared"
    except (OSError, ValueError):
        return "users"


def people():
    return [{"name": n, "role": u["role"]} for n, u in auth().get("users", {}).items() if u["on"]]


def user_op(me, req):
    """사이트 관리자는 모든 계정, 프로젝트 관리자는 검수자 계정만. 임시 비밀번호는 여기서 한 번만 돌려주고 저장하지 않는다"""
    op, name = req.get("op"), str(req.get("name") or "").strip()
    with AUTH_LOCK:
        d = auth()
        us, may, role = d["users"], CAN[me["role"]], req.get("role")
        if op in ("add", "role") and role not in may or op != "add" and name in us and us[name]["role"] not in may:
            return 403, {"error": "이 계정은 사이트 관리자만 다룰 수 있습니다."}
        if op == "add":
            if not NAME.fullmatch(name):
                return 400, {"error": "이름은 한글, 영문, 숫자로 20자까지 적어 주세요."}
            if name in us:
                return 400, {"error": "같은 이름이 이미 있습니다. 동명이인이면 이름 뒤에 부서를 붙여 주세요."}
            if len(us) >= 100:
                return 400, {"error": "계정은 100개까지 만들 수 있습니다."}
            us[name] = {"role": role, "on": True, "ver": 1, "tmp": True, "last": 0}
        elif name not in us:
            return 404, {"error": "없는 이름입니다."}
        u, pw = us[name], None
        if op in ("off", "role") and name == me["name"]:
            return 400, {"error": "자기 계정은 바꿀 수 없습니다. 다른 사이트 관리자에게 부탁하세요."}
        if op == "role":
            u["role"] = role
        if op in ("add", "reset") or op == "role" and u["tmp"] and role != "review":     # 초기 비밀번호인 채로 관리자가 되지 않게
            pw = INIT if u["role"] == "review" else "-".join("".join(secrets.choice(ABC) for _ in range(4)) for _ in range(3))
            u.update(new_pw(pw), tmp=True)
        elif op in ("off", "on"):
            u["on"] = op == "on"
        elif op != "role":
            return 400, {"error": "잘못된 요청"}
        if op != "add":
            u["ver"] += 1                      # 이미 들어와 있던 화면은 바로 로그아웃된다
        write_auth(d)
    return 200, {"ok": True, "password": pw, "users": user_list()}


def user_list():
    return [{"name": n, "role": u["role"], "on": u["on"], "tmp": u["tmp"], "last": u.get("last", 0)} for n, u in auth()["users"].items()]


def history(limit=200):
    """최근 바뀐 기록: 누가 언제 어느 기사의 무엇을 (같은 사람이 이어서 고친 것은 10분씩 묶임)"""
    c = connect()
    try:
        rows = c.execute("SELECT rowid,id,at,who,data FROM hist ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for rid, i, at, who, data in rows:
            nx = c.execute("SELECT data FROM hist WHERE id=? AND rowid>? ORDER BY rowid LIMIT 1", (i, rid)).fetchone() \
                or c.execute("SELECT data FROM art WHERE id=?", (i,)).fetchone()
            a, b = json.loads(data), json.loads(nx[0]) if nx and nx[0] else None
            keys = ["삭제"] if b is None else [k for k in b if k not in ("at", "who", "log", "orig", "by", "bat") and a.get(k) != b.get(k)]
            out.append({"id": i, "at": at, "who": who, "title": str(a.get("title", ""))[:80], "keys": keys,
                        "st": b.get("st") if b and a.get("st") != b.get("st") else None})
        return out
    finally:
        c.close()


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


class Denied(Exception):
    pass


def store(req, me):
    arts, meta = req.get("arts") or [], req.get("meta") or {}
    who = me["name"] or str(req.get("who") or "")[:40]
    review = me["role"] == "review"            # 검수자는 이미 있는 기사만 고칠 수 있다
    if not isinstance(arts, list) or not isinstance(meta, dict):
        raise ValueError("형식 오류")
    if me["role"] == "site":                   # 사이트 관리자는 기사를 보기만 한다
        raise Denied
    if review and (len(arts) > 50 or any(str(k).startswith("set.") for k in meta)):
        raise Denied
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
                if review:
                    was = json.loads(cur[2]) if cur and cur[2] else None
                    if was is None or data is None or data.get("orig") != was.get("orig") or data.get("as") != was.get("as"):
                        raise Denied
                if me["name"] and data is not None:      # 이름은 화면이 보낸 값이 아니라 로그인한 사람으로 적는다
                    old = json.loads(cur[2]) if cur and cur[2] else {}
                    if any(data.get(k) != old.get(k) for k in data if k not in ("as", "who", "by", "bat", "at")):
                        data["who"] = me["name"]
                    elif old:
                        data["who"] = old.get("who", "")
                    if data.get("st") != "ok":
                        data["by"] = ""
                    elif old.get("st") != "ok":
                        data["by"] = me["name"]
                    else:                                # 이미 승인된 기사는 담당이나 심층보도 표시가 바뀌어도 승인자를 지킨다
                        data["by"] = old.get("by") or old.get("who", "")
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
            me = session(self.headers.get("Cookie"))
            if not me or me["tmp"]:
                return self.out(401, {"app": "naver-review", "mode": mode(), "must": bool(me), "name": me["name"] if me else ""})
            m = re.search(r"(?:^|&)since=(\d{1,12})(?:&|$)", q)
            return self.out(200, {"app": "naver-review", "mode": mode(), "me": me, "people": people(), **state(int(m[1]) if m else 0)})
        if name in ("api/users", "api/hist"):
            me = session(self.headers.get("Cookie"))
            if not me or me["tmp"] or me["role"] not in CAN:
                return self.out(403, {"error": "관리자만 볼 수 있습니다."})
            return self.out(200, {"users": user_list()} if name == "api/users" else {"rows": history()})
        self.out(404, {"error": "없는 주소"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 < n <= MAX_BODY or self.headers.get("X-Naver-Review") != "1":
            self.close_connection = True
            return self.out(400, {"error": "잘못된 요청"})
        me = session(self.headers.get("Cookie"))
        if self.path not in ("/api/login", "/api/logout") and (not me or me["tmp"] and self.path != "/api/password"):
            self.close_connection = True
            return self.out(401, {"error": "로그인"})
        if self.path == "/api/users" and me["role"] not in CAN:
            self.close_connection = True
            return self.out(403, {"error": "관리자만 할 수 있습니다."})
        if self.path != "/api/save" and n > 4096:
            self.close_connection = True
            return self.out(400, {"error": "잘못된 요청"})
        try:
            req = json.loads(self.rfile.read(n))
            if self.path == "/api/login":
                return self.login(str(req.get("name") or "").strip(), str(req.get("password") or ""))
            if self.path == "/api/save":
                return self.out(200, store(req, me))
            if self.path == "/api/users":
                return self.out(*user_op(me, req))
            if self.path == "/api/password":
                return self.password(me, str(req.get("old") or ""), str(req.get("new") or ""))
            if self.path == "/api/logout":
                return self.out(200, {"ok": True}, extra=[("Set-Cookie", "nrv=; Path=/naver/; Max-Age=0; HttpOnly; SameSite=Strict")])
        except Denied:
            return self.out(403, {"error": "이 계정으로는 할 수 없는 일입니다. 프로젝트 관리자에게 부탁하세요."})
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.out(400, {"error": "잘못된 요청"})
        except (OSError, sqlite3.Error) as exc:
            print("저장 오류:", exc, flush=True)
            return self.out(500, {"error": "서버 오류"})
        self.out(404, {"error": "없는 주소"})

    def cookie(self, d, name):
        exp = int(time.time()) + DAYS * 86400
        return ("Set-Cookie", f"nrv={token(d, name, exp)}; Path=/naver/; Max-Age={DAYS * 86400}; HttpOnly; SameSite=Strict")

    def tries(self, name, limit=10):
        """10분 안에 틀린 횟수를 세고, 넘으면 True"""
        ip, now = self.headers.get("X-Real-IP") or self.client_address[0], time.time()
        with LOCK:
            for k in [k for k, v in FAILS.items() if now - v[-1] > 600]:
                del FAILS[k]
            rec = [x for x in FAILS.get((ip, name), []) if now - x < 600]
            tot = sum(len(v) for k, v in FAILS.items() if k[0] == ip)
            if len(rec) >= limit or tot >= 60:
                return True
            FAILS[(ip, name)] = rec + [now]
        return False

    def cleared(self, name):
        with LOCK:
            FAILS.pop((self.headers.get("X-Real-IP") or self.client_address[0], name), None)

    def login(self, name, pw):
        d = auth()
        users = "users" in d
        if self.tries(name[:40] if users else ""):
            return self.out(429, {"error": "여러 번 틀렸습니다. 10분 뒤에 다시 해 주세요."})
        u = d["users"].get(name) if users else d
        good = hmac.compare_digest(pw_hash(pw, u["salt"] if u else "00" * 16), u["hash"] if u else "0" * 64)
        if not good or users and not u["on"]:
            return self.out(403, {"error": "이름이나 비밀번호가 다릅니다." if users else "비밀번호가 다릅니다."})
        self.cleared(name[:40] if users else "")
        if users:
            with AUTH_LOCK:
                d = auth()
                d["users"][name]["last"] = int(time.time())
                write_auth(d)
        self.out(200, {"ok": True, "must": bool(users and u["tmp"])}, extra=[self.cookie(d, name)])

    def password(self, me, old, new):
        if me["role"] == "shared":
            return self.out(400, {"error": "공용 비밀번호는 녹음 PC 터미널에서 바꿉니다."})
        if len(new) < 8 or len(new) > 200:
            return self.out(400, {"error": "새 비밀번호는 8자 이상이어야 합니다."})
        if new == INIT:
            return self.out(400, {"error": "초기 비밀번호는 계속 쓸 수 없습니다. 다른 비밀번호로 정해 주세요."})
        if self.tries(me["name"]):
            return self.out(429, {"error": "여러 번 틀렸습니다. 10분 뒤에 다시 해 주세요."})
        with AUTH_LOCK:
            d = auth()
            u = d["users"][me["name"]]
            if not hmac.compare_digest(pw_hash(old, u["salt"]), u["hash"]):
                return self.out(403, {"error": "지금 비밀번호가 다릅니다."})
            if old == new:
                return self.out(400, {"error": "지금과 다른 비밀번호로 정해 주세요."})
            u.update(new_pw(new), tmp=False, ver=u["ver"] + 1)
            write_auth(d)
        self.cleared(me["name"])
        self.out(200, {"ok": True}, extra=[self.cookie(d, me["name"])])


if __name__ == "__main__":
    if sys.argv[1:2] in (["admin"], ["password"]):
        try:
            ask_admin(" ".join(sys.argv[2:]))
        except (KeyboardInterrupt, EOFError):
            sys.exit("\n그만두었습니다. 바뀐 것은 없습니다.")
        sys.exit()
    if not os.path.exists(AUTH):
        sys.exit("관리자가 없습니다: python3 naver_review.py admin")
    init_db()
    for fn in (backup_loop, watch_loop):
        threading.Thread(target=fn, daemon=True).start()
    print(f"검수실 시작 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
