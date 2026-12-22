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
import html
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.request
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
ME, PAGE = os.path.abspath(__file__), os.path.join(HERE, "index.html")
BUILD = {"py": os.path.getmtime(ME), "v": 0}
FAILS = {}


def build():
    """화면 파일의 판. 바뀌면 열려 있던 화면이 새로 고친다. 서버도 바뀌었으면 다시 시작한 뒤에 알린다"""
    if os.path.getmtime(ME) == BUILD["py"]:
        BUILD["v"] = int(os.path.getmtime(PAGE) * 1000)
    return BUILD["v"]


# ------------------------------------------------------------ 계정
# auth.json = {"secret", "users": {이름: {roles, salt, hash, on, ver, tmp, last}}}
# roles 는 여러 개를 함께 켤 수 있다. 할 수 있는 일은 켠 권한을 모두 합친 것이다.
#   review 일반검수(고치기, 승인) · deep 심층선별(후보 평가) · admin 프로젝트 관리(불러오기, 설정, 최종 선정, 검수자 계정)
#   site 사이트 관리(모든 계정). 계정을 만드는 사람이 승인까지 하지 않게 다른 권한과 함께 켜지 못한다
# 예전 설치는 {"secret", "salt", "hash"} 공용 비밀번호 하나. 관리자를 만들면 그때부터 계정 방식으로 바뀐다.
NAME = re.compile(r"[0-9A-Za-z가-힣][0-9A-Za-z가-힣 ._-]{0,19}")
STAFF = {"review", "deep"}
ROLES = STAFF | {"admin", "site"}
OLD = {"review": ["review"], "deep": ["deep"], "admin": ["admin", "review", "deep"], "site": ["site"]}     # 권한이 하나뿐이던 때의 계정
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
    for u in (us or {}).values():
        if "roles" not in u:
            u["roles"] = OLD.get(u.pop("role", ""), ["review"])
    if us and not any("site" in u["roles"] for u in us.values()):     # 권한을 나누기 전에 만든 첫 관리자
        next((u for u in us.values() if "admin" in u["roles"]), next(iter(us.values())))["roles"] = ["site"]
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
        d["users"][name] = {"roles": ["site"], "on": True, "ver": old.get("ver", 0) + 1, "tmp": False, "last": old.get("last", 0), **new_pw(pw)}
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
    """로그인한 사람 {"name", "roles", "tmp", "shared"} 또는 None. shared 는 예전 공용 비밀번호"""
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
            return {"name": "", "roles": ["admin", "review", "deep"], "tmp": False, "shared": True}
        u = d["users"].get(name)
        return {"name": name, "roles": u["roles"], "tmp": u["tmp"], "shared": False} if u and u["on"] and u["ver"] == ver else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def mode():
    try:
        return "users" if "users" in auth() else "shared"
    except (OSError, ValueError):
        return "users"


def people():
    return [{"name": n, "roles": u["roles"]} for n, u in auth().get("users", {}).items() if u["on"]]


def manager(me):
    return "site" in me["roles"] or "admin" in me["roles"]


KO = {"review": "일반검수", "deep": "심층선별", "admin": "프로젝트 관리", "site": "사이트 관리"}


def user_op(me, req):
    """사이트 관리자는 모든 계정, 프로젝트 관리자는 일반검수·심층선별 계정만. 임시 비밀번호는 여기서 한 번만 돌려주고 저장하지 않는다"""
    op, name = req.get("op"), str(req.get("name") or "").strip()
    may = ROLES if "site" in me["roles"] else STAFF
    new = req.get("roles")
    with AUTH_LOCK:
        d = auth()
        us = d["users"]
        if op in ("add", "roles"):
            if not isinstance(new, list) or not new or not all(isinstance(x, str) for x in new) or not set(new) <= ROLES:
                return 400, {"error": "권한을 하나 이상 골라 주세요."}
            if not set(new) <= may:
                return 403, {"error": "이 권한은 사이트 관리자만 줄 수 있습니다."}
            if "site" in new and len(set(new)) > 1:
                return 400, {"error": "사이트 관리는 다른 권한과 함께 켤 수 없습니다. 계정을 따로 만들어 주세요."}
            new = [r for r in KO if r in new]
        if op == "add":
            if not NAME.fullmatch(name):
                return 400, {"error": "이름은 한글, 영문, 숫자로 20자까지 적어 주세요."}
            if name in us:
                return 400, {"error": "같은 이름이 이미 있습니다. 동명이인이면 이름 뒤에 부서를 붙여 주세요."}
            if len(us) >= 100:
                return 400, {"error": "계정은 100개까지 만들 수 있습니다."}
            us[name] = {"roles": new, "on": True, "ver": int(time.time()), "tmp": True, "last": 0}     # ver: 초기화 뒤 같은 이름을 다시 만들어도 예전 로그인이 통하지 않게
        elif name not in us:
            return 404, {"error": "없는 이름입니다."}
        elif not set(us[name]["roles"]) <= may:
            return 403, {"error": "이 계정은 사이트 관리자만 다룰 수 있습니다."}
        elif op in ("off", "roles") and name == me["name"]:
            return 400, {"error": "자기 계정은 바꿀 수 없습니다. 다른 관리자에게 부탁하세요."}
        u, pw, was = us[name], None, us[name]["roles"]
        if op == "roles":
            u["roles"] = new
        if op in ("add", "reset") or op == "roles" and u["tmp"] and not set(new) <= STAFF:     # 초기 비밀번호인 채로 관리자가 되지 않게
            pw = INIT if set(u["roles"]) <= STAFF else "-".join("".join(secrets.choice(ABC) for _ in range(4)) for _ in range(3))
            u.update(new_pw(pw), tmp=True)
        elif op in ("off", "on"):
            u["on"] = op == "on"
        elif op != "roles":
            return 400, {"error": "잘못된 요청"}
        if op != "add":
            u["ver"] += 1                      # 이미 들어와 있던 화면은 바로 로그아웃된다
        write_auth(d)
        ko = lambda r: ", ".join(KO[x] for x in r)
        account_log(me["name"], name, {"add": f"계정 추가 ({ko(u['roles'])})", "reset": "비밀번호 초기화", "off": "사용 중지", "on": "다시 사용",
                                       "roles": f"권한 변경: {ko(was)} → {ko(u['roles'])}"}[op])
    return 200, {"ok": True, "password": pw, "users": user_list()}


# ------------------------------------------------------------ 홈페이지 확인: 영상과 사진이 있는지, "입력" 시각
HOSTS = {"kjmbc.co.kr", "www.kjmbc.co.kr"}      # 여기 적은 홈페이지의 기사만 읽는다
PAGE_LOCK = threading.Lock()                   # 한 번에 하나씩, 천천히 읽는다
MISS = {}                                      # 못 읽은 기사는 1분 동안 다시 읽지 않는다


def at_home(url):
    return bool(re.fullmatch(r"https?://([a-z0-9.-]+)/NewsArticle/\d+/?", url)) and url.split("/")[2] in HOSTS


class SameHome(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not at_home(newurl):
            raise OSError("다른 주소로 넘어감")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "naver-review/1.0 (article check)"})
    with urllib.request.build_opener(SameHome).open(req, timeout=12) as r:
        return r.read(3_000_000).decode("utf-8", "replace")


def read_page(url, page):
    """기사 HTML에서 {u 주소, v 영상 수, n 본문 사진 수, t 입력 시각, r 기자}. 모양이 달라 못 읽으면 None"""
    k = page.find('class="news-article-body"')
    t = re.search(r'class="input_dt">\s*입력\s*(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', page)
    if k < 0 or not t:
        return None
    body = re.split(r'class="(?:daum-banner|tag)"', page[k:])[0]
    r = re.search(r'class="reporter">\s*([^<]*?)\s*(?:기자)?\s*<', page)
    return {"u": url, "v": len(re.findall(r"<(?:iframe|video|embed|object)\b", body, re.I)), "n": len(re.findall(r"<img\b", body, re.I)),
            "t": t[1], "r": html.unescape(r[1])[:60] if r else ""}


def page_of(req):
    i = str(req.get("id") or "")
    c = connect()
    try:
        a = c.execute("SELECT data FROM art WHERE id=?", (i,)).fetchone()
        url = str(json.loads(a[0]).get("url", "")).strip() if a and a[0] else ""
        if not at_home(url):
            return 400, {"error": "홈페이지 기사 주소가 아닙니다."}
        with PAGE_LOCK:
            old = c.execute("SELECT data FROM page WHERE id=?", (i,)).fetchone()
            old = json.loads(old[0]) if old else None
            if old and old["u"] == url and (not req.get("again") or time.time() - old.get("at", 0) < 10):
                return 200, {"d": old}
            if time.time() - MISS.get(url, 0) < 60 and not req.get("again"):
                return 502, {"error": "홈페이지를 읽지 못했습니다."}
            try:
                d = read_page(url, download(url))
            except (OSError, ValueError) as exc:
                print("홈페이지 읽기:", i, exc, flush=True)
                d = None
            time.sleep(0.3)
            if not d:
                MISS[url] = time.time()
                return 502, {"error": "홈페이지를 읽지 못했습니다."}
        d["at"] = int(time.time())
        with LOCK:
            c.execute("BEGIN IMMEDIATE")
            rev = c.execute("SELECT n FROM seq").fetchone()[0] + 1
            c.execute("INSERT INTO page VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET ver=excluded.ver,data=excluded.data", (i, rev, json.dumps(d, ensure_ascii=False)))
            c.execute("UPDATE seq SET n=?", (rev,))
            c.commit()
        return 200, {"d": d}
    finally:
        c.close()


# ------------------------------------------------------------ 사이트 초기화 (사이트 관리자만)
def epoch(c):
    """초기화할 때마다 바뀌는 값. 초기화 전부터 열려 있던 화면이 지운 기사를 다시 올리지 못하게 한다"""
    r = c.execute("SELECT v FROM info WHERE k='epoch'").fetchone()
    return r[0] if r else ""


def last_reset():
    try:
        with open(os.path.join(BK, "last_reset.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if os.path.exists(os.path.join(BK, d["file"])) and time.time() - d["at"] < 3 * 86400 else None     # 3일이 지나면 웹에서는 되돌리지 않는다
    except (OSError, ValueError, KeyError):
        return None


def snapshot(c, kind):
    """지금 자료를 통째로 남긴다. 종류마다 최근 5개"""
    name = f"{kind}_{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(2)}.db"
    out = os.path.join(BK, name)
    b = sqlite3.connect(out + ".tmp")
    c.backup(b)
    b.close()
    os.replace(out + ".tmp", out)
    for f in sorted(glob.glob(os.path.join(BK, kind + "_*.db")))[:-5]:
        os.remove(f)
        if os.path.exists(f[:-3] + ".json"):
            os.remove(f[:-3] + ".json")
    return name


def reset_site(me, req):
    """기사, 검수 기록, 평가, 설정, 다른 계정을 모두 지우고 지금 로그인한 사이트 관리자만 남긴다. undo: 마지막 초기화를 되돌린다"""
    undo = bool(req.get("undo"))
    with AUTH_LOCK:
        d = auth()
        u = d["users"][me["name"]]
        if not hmac.compare_digest(pw_hash(str(req.get("password") or ""), u["salt"]), u["hash"]):
            return 403, {"error": "비밀번호가 다릅니다."}
        mark = last_reset()
        if undo and not mark:
            return 400, {"error": "되돌릴 초기화가 없습니다."}
        with LOCK:
            c = connect()
            try:
                name = snapshot(c, "undo" if undo else "reset")
                if undo:
                    c.execute("ATTACH ? AS old", (os.path.join(BK, mark["file"]),))
                c.execute("BEGIN IMMEDIATE")
                rev = c.execute("SELECT n FROM seq").fetchone()[0] + 1
                if undo:
                    for t in ("art", "ev", "hist", "meta", "acct"):
                        if t != "acct":
                            c.execute(f"DELETE FROM main.{t}")
                        c.execute(f"INSERT INTO main.{t} SELECT * FROM old.{t} ORDER BY rowid")
                else:
                    for t in ("art", "ev", "hist", "meta", "acct", "page"):
                        c.execute(f"DELETE FROM {t}")
                c.execute("INSERT INTO info VALUES('epoch',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (secrets.token_hex(6),))
                c.execute("UPDATE seq SET n=?", (rev,))
                c.commit()
            finally:
                c.close()                      # commit 전이면 되돌려진다
        f = os.path.join(BK, "last_reset.json")
        if undo:
            what = "사이트 초기화를 되돌림"
            with open(os.path.join(BK, mark["file"][:-3] + ".json"), encoding="utf-8") as h:
                d["users"] = {**json.load(h)["users"], **d["users"]}
            write_auth(d)
            os.remove(f)
        else:
            what = f"사이트 초기화 (다른 계정 {len(d['users']) - 1}개 삭제)"
            fd = os.open(os.path.join(BK, name[:-3] + ".json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as h:
                json.dump(d, h, ensure_ascii=False)
            d["users"] = {me["name"]: u}
            write_auth(d)
            with open(f, "w", encoding="utf-8") as h:
                json.dump({"file": name, "at": int(time.time()), "who": me["name"]}, h, ensure_ascii=False)
    account_log(me["name"], "사이트", what)
    return 200, {"ok": True}


def account_log(who, name, text):
    with LOCK:
        c = connect()
        try:
            c.execute("INSERT INTO acct VALUES(?,?,?,?)", (int(time.time()), who, name, text))
            c.commit()
        finally:
            c.close()


def account_rows():
    c = connect()
    try:
        return [dict(zip(("at", "who", "name", "text"), r)) for r in c.execute("SELECT at,who,name,text FROM acct ORDER BY at DESC, rowid DESC LIMIT 100")]
    finally:
        c.close()


def user_list():
    return [{"name": n, "roles": u["roles"], "on": u["on"], "tmp": u["tmp"], "last": u.get("last", 0)} for n, u in auth()["users"].items()]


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
            keys = ["삭제"] if b is None else [k for k in b if k not in ("at", "who", "log", "orig", "by", "bat", "cby", "ncb", "cr", "src", "hb", "ht", "xb") and a.get(k) != b.get(k)
                                                and not (k in ("hq", "hw") and a.get("st") != b.get("st"))]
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
      CREATE TABLE IF NOT EXISTS ev(id TEXT, who TEXT, ver INT NOT NULL, data TEXT, PRIMARY KEY(id, who));
      CREATE TABLE IF NOT EXISTS acct(at INT, who TEXT, name TEXT, text TEXT);
      CREATE TABLE IF NOT EXISTS page(id TEXT PRIMARY KEY, ver INT NOT NULL, data TEXT);
      CREATE TABLE IF NOT EXISTS info(k TEXT PRIMARY KEY, v TEXT);
      CREATE TABLE IF NOT EXISTS seq(n INT);""")
    if not c.execute("SELECT 1 FROM seq").fetchone():
        c.execute("INSERT INTO seq VALUES(0)")
    c.commit()
    c.close()


def row(r):
    return {"id": r[0], "ver": r[1], "data": json.loads(r[2]) if r[2] else None}


def state(since, me):
    c = connect()
    try:
        c.execute("BEGIN")
        rev = c.execute("SELECT n FROM seq").fetchone()[0]
        if since > rev:            # 사본으로 되돌린 뒤: 처음부터 다시 받게 한다
            return {"rev": rev, "e": epoch(c), "reload": True, "arts": [], "meta": {}, "evals": []}
        arts = [row(r) for r in c.execute("SELECT id,ver,data FROM art WHERE ver>? ORDER BY rowid", (since,))]
        meta = {k: json.loads(v) for k, v in c.execute("SELECT k,v FROM meta WHERE ver>?", (since,))}
        # 다른 창에서 내 평가를 저장했으면, 가려져 있던 그 기사의 다른 평가도 함께 보낸다
        evals = evals_for(c, me, "WHERE ver>? OR id IN (SELECT id FROM ev WHERE who=? AND ver>?)", (since, me["name"], since))
        pages = [{"id": i, "d": json.loads(d)} for i, d in c.execute("SELECT id,data FROM page WHERE ver>?", (since,))]
        return {"rev": rev, "e": epoch(c), "arts": arts, "meta": meta, "evals": evals, "pages": pages}
    finally:
        c.close()


def evals_for(c, me, where, args):
    """평가 목록. 심층선별 권한이 있으면 자기 평가를 저장하기 전에는 다른 사람의 점수를 가린다 (자기가 쓴 기사는 평가할 수 없으니 관리자에게는 보여 준다)"""
    if not {"deep", "admin", "site"} & set(me["roles"]):
        return []
    out, blind = [], "deep" in me["roles"] and not me["shared"]
    for i, w, d in c.execute("SELECT id,who,data FROM ev " + where, args).fetchall():
        hide = False
        if blind and w != me["name"] and d:
            mine = c.execute("SELECT data FROM ev WHERE id=? AND who=?", (i, me["name"])).fetchone()
            hide = not (mine and mine[0]) and not ("admin" in me["roles"] and me["name"] in author(c, i))
        out.append({"id": i, "who": w, "data": {"hidden": True} if hide else json.loads(d) if d else None})
    return out


def author(c, i):
    a = c.execute("SELECT data FROM art WHERE id=?", (i,)).fetchone()
    return [x.strip() for x in re.split("[,;]", str(json.loads(a[0]).get("names", "")))] if a and a[0] else []


def evaluate(req, me):
    """심층보도 후보 한 건에 대한 한 사람의 평가를 저장한다 (data 가 없으면 지운다)"""
    i, d = str(req.get("id") or ""), req.get("data")
    who = me["name"] or str(req.get("who") or "").strip()[:20]
    if not who:
        return 400, {"error": "이름을 먼저 적어 주세요."}
    if d is not None:
        sc = d.get("score")
        if not (isinstance(sc, list) and len(sc) == 5 and all(type(x) is int and 0 <= x <= 2 for x in sc)) or d.get("op") not in ("추천", "예비", "제외"):
            return 400, {"error": "다섯 기준의 점수와 의견을 모두 골라 주세요."}
        d = {"score": sc, "op": d["op"], "note": str(d.get("note") or "")[:2000], "at": int(time.time())}
    with LOCK:
        c = connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            if not author(c, i):
                return 404, {"error": "없는 기사입니다."}
            if who in author(c, i):
                return 403, {"error": "자기가 쓴 기사는 평가할 수 없습니다."}
            rev = c.execute("SELECT n FROM seq").fetchone()[0] + 1
            c.execute("INSERT INTO ev VALUES(?,?,?,?) ON CONFLICT(id,who) DO UPDATE SET ver=excluded.ver,data=excluded.data",
                      (i, who, rev, json.dumps(d, ensure_ascii=False) if d else None))
            c.execute("UPDATE seq SET n=?", (rev,))
            c.commit()
            return 200, {"ok": True, "evals": evals_for(c, me, "WHERE id=?", (i,))}
        finally:
            c.close()                          # commit 전이면 되돌려진다


class Denied(Exception):
    pass


def last_data(c, i):
    r = c.execute("SELECT data FROM hist WHERE id=? ORDER BY rowid DESC LIMIT 1", (i,)).fetchone()
    return json.loads(r[0]) if r and r[0] else {}


def undone(c, i, was, data):
    """승인이나 보류가 풀린 기사를 [되돌리기]로 그대로 돌려놓는 것이면 풀리기 직전 판, 아니면 {}. 승인자와 보류한 사람을 지키는 데 쓴다"""
    if not was or not data or data.get("st") == was.get("st") or data.get("st") not in ("ok", "hold", "out"):
        return {}
    p = last_data(c, i)
    skip = {"at", "who", "by", "bat", "hb", "ht", "hq", "xb", "as", "memo", "deep", "cand", "cby", "nc", "ncb", "cr"}
    return p if p and all(p.get(k) == data.get(k) for k in {*p, *data} - skip) else {}


def in_months(c, a):
    """대상 월의 기사이거나, 시각이나 대상 월을 몰라 판단할 수 없으면 True"""
    r = c.execute("SELECT v FROM meta WHERE k='set.mon'").fetchone()
    mon = re.findall(r"\d{4}-\d\d", json.loads(r[0]) if r and r[0] else "")
    t = str(a.get("time", ""))
    return not mon or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", t) or t[:7] in mon


def allowed(c, me, i, was, old, data):
    """이 사람이 이 기사를 이렇게 바꿔도 되는가. was 지금 판(없으면 None), old 지금 판 또는 지우기 직전 판"""
    roles = set(me["roles"])
    if "admin" not in roles:                   # 있는 기사만, 원본·담당·최종 선정은 그대로
        if was is None or data is None or data.get("orig") != was.get("orig") or data.get("as") != was.get("as") or data.get("src") != was.get("src") \
                or bool(data.get("deep")) != bool(was.get("deep")):
            return False
        if was.get("cand") and not data.get("cand") and was.get("cby") != me["name"]:
            return False                       # 추천 취소는 추천한 사람과 관리자만
        if "review" not in roles and any(data.get(k) != was.get(k) for k in {*data, *was} - {"cand", "cby", "nc", "ncb", "cr", "at", "who", "by", "bat"}):
            return False                       # 심층선별만 있으면 후보 추천과 빼기만
    if data is None:
        return True
    if data.get("st") == "out" and old.get("st") != "out" and in_months(c, data):
        return False                           # 제외는 시각이 대상 월 밖인 기사만. 건수를 맞추려고 빼는 일을 막는다
    if old.get("st") == "out" and data.get("st") != "out" and "admin" not in roles and old.get("xb") != me["name"]:
        return False                           # 다시 넣기는 제외한 사람과 프로젝트 관리자만
    if data.get("st") == "ok" and "review" not in roles and old.get("st") != "ok":
        return False                           # 승인은 일반검수 권한이 있어야 한다
    if me["name"] and data.get("deep") and not old.get("deep"):
        ev = {r[0] for r in c.execute("SELECT who FROM ev WHERE id=? AND data IS NOT NULL", (i,))}
        # 최종 선정: 확정하는 사람 말고 다른 사람의 평가, 추천한 사람 말고 다른 사람의 평가가 있어야 한다
        return bool(ev - {me["name"]} and ev - {old.get("cby") or ""})
    return True


def store(req, me):
    arts, meta = req.get("arts") or [], req.get("meta") or {}
    who = me["name"] or str(req.get("who") or "")[:40]
    roles = set(me["roles"])
    admin = "admin" in roles
    if not roles & {"admin", "review", "deep"}:        # 사이트 관리자는 기사를 보기만 한다
        raise Denied
    if not admin and (len(arts) > 50 or any("review" not in roles or str(k).startswith("set.") for k in meta)):
        raise Denied
    now, ok, bad, no = int(time.time()), [], [], 0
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
                was = json.loads(cur[2]) if cur and cur[2] else None
                old = was or (last_data(c, i) if cur else {})      # 지운 기사를 되돌릴 때는 지우기 직전의 기록을 따른다
                back = undone(c, i, was, data)
                if not allowed(c, me, i, was, {**old, "st": back["st"]} if back else old, data):          # 이 기사만 빼고 나머지는 저장한다
                    no += 1
                    continue
                if me["name"] and data is not None:      # 이름은 화면이 보낸 값이 아니라 로그인한 사람으로 적는다
                    if any(data.get(k) != old.get(k) for k in data if k not in ("as", "who", "by", "bat", "at", "deep", "crit", "cand", "cby", "nc", "ncb", "cr", "src")):
                        data["who"] = me["name"]
                    elif old:
                        data["who"] = old.get("who", "")
                    data["cby"] = (old.get("cby", "") if old.get("cand") else me["name"]) if data.get("cand") else ""
                    if data.get("kp"):       # 그대로 둔 사람
                        had = {x.get("k"): x.get("w", "") for x in old.get("kp") or []}
                        data["kp"] = [{"k": str(x.get("k"))[:60], "w": had.get(x.get("k"), me["name"]), "at": x.get("at", 0)} for x in data["kp"][:60]]
                    data["ncb"] = (old.get("ncb", "") if old.get("nc") else me["name"]) if data.get("nc") else ""
                    data["xb"] = "" if data.get("st") != "out" else back.get("xb", "") if back else old.get("xb", "") if old.get("st") == "out" else me["name"]
                    # 보류한 사람: 처음 보류한 사람을 지킨다
                    data["hb"] = "" if data.get("st") != "hold" else (back.get("hb") or back.get("who", "")) if back else (old.get("hb") or old.get("who", "")) if old.get("st") == "hold" else me["name"]
                    if data.get("st") != "ok":
                        data["by"] = ""
                    elif back:
                        data["by"] = back.get("by") or back.get("who", "")
                    elif old.get("st") != "ok":
                        data["by"] = me["name"]
                    else:                                # 이미 승인된 기사는 담당이나 심층보도 표시가 바뀌어도 승인자를 지킨다
                        data["by"] = old.get("by") or old.get("who", "")
                if cur and cur[2]:         # 고치기 전 판을 남긴다 (같은 사람이 이어서 고치면 10분에 한 번)
                    last = c.execute("SELECT at,who FROM hist WHERE id=? ORDER BY at DESC LIMIT 1", (i,)).fetchone()
                    if data is None or not last or last[1] != who or now - last[0] > 600 or was["st"] != "wait" and data.get("st") != was["st"]:
                        c.execute("INSERT INTO hist VALUES(?,?,?,?,?)", (i, cur[1], now, who, cur[2]))
                text = None if data is None else json.dumps(data, ensure_ascii=False)
                c.execute("INSERT INTO art VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET ver=excluded.ver,data=excluded.data", (i, rev, text))
                ok.append(i)
            if no and not ok and not bad:
                raise Denied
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
    while True:
        time.sleep(15)
        try:
            if os.path.getmtime(ME) != BUILD["py"]:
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
        try:
            self.get()
        except ConnectionError:
            self.close_connection = True       # 받는 도중에 창을 닫음
        except (OSError, ValueError, sqlite3.Error) as exc:
            print("읽기 오류:", exc, flush=True)
            self.out(500, {"error": "서버 오류"})

    def get(self):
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
            return self.out(200, {"app": "naver-review", "mode": mode(), "v": build(), "me": me, "people": people(), **state(int(m[1]) if m else 0, me)})
        if name in ("api/users", "api/hist"):
            me = session(self.headers.get("Cookie"))
            if not me or me["tmp"] or not manager(me):
                return self.out(403, {"error": "관리자만 볼 수 있습니다."})
            return self.out(200, {"users": user_list()} if name == "api/users" else {"rows": history(), "acct": account_rows(), "reset": last_reset() if "site" in me["roles"] else None})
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
        if self.path == "/api/users" and (me["shared"] or not manager(me)):
            self.close_connection = True
            return self.out(403, {"error": "관리자만 할 수 있습니다."})
        if self.path == "/api/reset" and (me["shared"] or "site" not in me["roles"]):
            self.close_connection = True
            return self.out(403, {"error": "사이트 관리자만 할 수 있습니다."})
        if self.path != "/api/save" and n > 16384:
            self.close_connection = True
            return self.out(400, {"error": "잘못된 요청"})
        try:
            req = json.loads(self.rfile.read(n))
            if self.path == "/api/login":
                return self.login(str(req.get("name") or "").strip(), str(req.get("password") or ""))
            if self.path in ("/api/save", "/api/eval"):
                c = connect()
                try:
                    if str(req.get("e") or "") != epoch(c):
                        return self.out(409, {"error": "사이트가 초기화되었습니다. 화면을 새로 고칩니다."})
                finally:
                    c.close()
            if self.path == "/api/save":
                return self.out(200, store(req, me))
            if self.path == "/api/reset":
                if self.tries("초기화 " + me["name"]):
                    return self.out(429, {"error": "여러 번 틀렸습니다. 10분 뒤에 다시 해 주세요."})
                r = reset_site(me, req)
                if r[0] != 403:
                    self.cleared("초기화 " + me["name"])
                return self.out(*r)
            if self.path == "/api/users":
                return self.out(*user_op(me, req))
            if self.path == "/api/page":
                return self.out(*page_of(req))
            if self.path == "/api/eval":
                if "deep" not in me["roles"]:
                    raise Denied
                return self.out(*evaluate(req, me))
            if self.path == "/api/password":
                return self.password(me, str(req.get("old") or ""), str(req.get("new") or ""))
            if self.path == "/api/logout":
                return self.out(200, {"ok": True}, extra=[("Set-Cookie", "nrv=; Path=/naver/; Max-Age=0; HttpOnly; SameSite=Strict")])
        except Denied:
            return self.out(403, {"error": "이 권한으로는 할 수 없는 일입니다. 프로젝트 관리자에게 물어보세요."})
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.out(400, {"error": "잘못된 요청"})
        except ConnectionError:
            self.close_connection = True
            return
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
        if me["shared"]:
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
