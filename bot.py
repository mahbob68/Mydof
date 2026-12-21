import ctypes
import datetime
import http.cookiejar
import json
import os
import random
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

# تنظیم کنسول و مدیریت انرژی برای اجرای ۲۴ ساعته در ویندوز ۷
if sys.platform == "win32":
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
        STD_INPUT_HANDLE = -10
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        h_stdin = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(h_stdin, ctypes.byref(mode)):
            new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
            kernel32.SetConsoleMode(h_stdin, new_mode)
    except Exception:
        pass
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def set_windows_keep_awake(enable: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


# ======================= ۱. تنظیمات حساب و هدف =======================
# در نسخهٔ exe تنظیمات از فایل config.json خوانده می‌شود (نه از داخل کد):
#   %APPDATA%\MyDotBot\config.json
# فایل‌های تاریخچه، کوکی و لاگ هم در همین پوشه ذخیره می‌شوند.

if getattr(sys, "frozen", False):
    DATA_DIR = os.path.join(
        os.environ.get("APPDATA") or os.path.dirname(sys.executable), "MyDotBot"
    )
else:
    DATA_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    pass

CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
CONFIG_TEMPLATE = {
    "username": "comedy",
    "password": "",
    "target_username": "babakzanjani",
    "target_lists": ["followers", "following"],
}


def _read_config() -> tuple:
    """خروجی: (دیکشنری تنظیمات، آیا فایل وجود دارد ولی خراب است)"""
    if not os.path.exists(CONFIG_FILE):
        return {}, False
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:  # utf-8-sig = BOM نوت‌پد
            data = json.load(f)
        return (data, False) if isinstance(data, dict) else ({}, True)
    except Exception:
        return {}, True


_CFG, CONFIG_BROKEN = _read_config()

MY_USER = str(_CFG.get("username") or "").strip()  # نام کاربری، ایمیل یا شماره موبایل
MY_PASS = str(_CFG.get("password") or "")  # رمز عبور
TARGET_USERNAME = str(_CFG.get("target_username") or "").strip().lstrip("@")  # پیج هدف (بدون @)
_lists = _CFG.get("target_lists")
TARGET_LISTS = (
    [x for x in _lists if x in ("followers", "following")]
    if isinstance(_lists, list)
    else []
) or ["followers", "following"]  # ابتدا دنبال‌کنندگان، سپس دنبال‌شوندگان

# ترتیب چرخشی فعالیت‌ها (فقط فالو و لایک)
ACTION_CYCLE = ["follow", "like"]

BASE_API = "https://api.mydot.one/mydot/api/v1"

# تنظیمات رفتار انسانی‌گونه
MIN_FOLLOW_DELAY = 5.0          # حداقل مکث بین دو فعالیت موفق (ثانیه)
MAX_FOLLOW_DELAY = 12.0         # حداکثر مکث بین دو فعالیت موفق (ثانیه)
MIN_SKIP_DELAY = 1.2            # حداقل مکث وقتی موردی رد می‌شود
MAX_SKIP_DELAY = 3.0            # حداکثر مکث وقتی موردی رد می‌شود
BREAK_EVERY_MIN = 12            # حداقل تعداد فعالیت قبل از استراحت کوتاه
BREAK_EVERY_MAX = 18            # حداکثر تعداد فعالیت قبل از استراحت کوتاه
BREAK_DURATION_MIN = 25         # حداقل زمان استراحت بین دسته‌ها (ثانیه)
BREAK_DURATION_MAX = 60         # حداکثر زمان استراحت بین دسته‌ها (ثانیه)
PROFILE_VIEW_CHANCE = 0.30      # احتمال باز کردن پست‌های پروفایل قبل از فالو (۳۰٪)

NET_CHECK_INTERVAL = 10         # فاصله بررسی اتصال اینترنت هنگام قطعی (ثانیه)

BASE_DIR = DATA_DIR
_SAFE_USER_TAG = re.sub(r"[^a-zA-Z0-9_-]", "_", MY_USER.strip()) or "default"
HISTORY_FILE = os.path.join(BASE_DIR, "followed_users.txt")
LIKED_FILE = os.path.join(BASE_DIR, "liked_dots.txt")
COOKIE_FILE = os.path.join(BASE_DIR, f"mydot_cookie_{_SAFE_USER_TAG}.txt")
STATS_FILE = os.path.join(BASE_DIR, "follow_stats.json")
STATE_FILE = os.path.join(BASE_DIR, "bot_state.json")
LOG_FILE = os.path.join(BASE_DIR, "bot_log.txt")

SSL_CONTEXT = ssl.create_default_context()
SSL_CONTEXT.check_hostname = False
SSL_CONTEXT.verify_mode = ssl.CERT_NONE


def _write_log_file(line: str) -> None:
    """ذخیرهٔ لاگ در فایل (چون نسخهٔ exe پنجره ندارد). از ۲ مگابایت بیشتر شود، فایل قبلی کنار گذاشته می‌شود."""
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
            old = LOG_FILE + ".old"
            if os.path.exists(old):
                os.remove(old)
            os.replace(LOG_FILE, old)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def log_out(text: str) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] {text}"
    _write_log_file(line)
    if sys.platform == "win32":
        line = "".join(ch for ch in line if ord(ch) <= 0xFFFF)
    try:
        print(line, flush=True)
    except (UnicodeEncodeError, OSError):
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        safe = line.encode(enc, errors="replace").decode(enc, errors="replace")
        try:
            print(safe, flush=True)
        except Exception:
            pass


# ======================= ۲. مدیریت تاریخچه، وضعیت صفحه و آمار =======================

def load_id_file(filepath: str) -> set:
    if not os.path.exists(filepath):
        return set()
    with open(filepath, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def save_id_file(filepath: str, item_id: str, target_set: set) -> None:
    if item_id and item_id not in target_set:
        target_set.add(item_id)
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(item_id + "\n")


def load_history() -> set:
    return load_id_file(HISTORY_FILE)


def save_to_history(uid: str, history_set: set) -> None:
    save_id_file(HISTORY_FILE, uid, history_set)


def load_state() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def load_follow_timestamps() -> list:
    if not os.path.exists(STATS_FILE):
        return []
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def record_successful_follow() -> int:
    now_ts = time.time()
    cutoff_24h = now_ts - 86400

    timestamps = load_follow_timestamps()
    timestamps.append(now_ts)
    timestamps = [ts for ts in timestamps if ts >= (now_ts - 7 * 86400)]

    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(timestamps, f)

    return sum(1 for ts in timestamps if ts >= cutoff_24h)


def get_24h_count() -> int:
    cutoff_24h = time.time() - 86400
    return sum(1 for ts in load_follow_timestamps() if ts >= cutoff_24h)


# ======================= ۳. بررسی اتصال اینترنت و نشست =======================

def is_internet_connected() -> bool:
    try:
        with socket.create_connection(("8.8.8.8", 53), timeout=4):
            return True
    except OSError:
        return False


def wait_for_internet() -> None:
    if is_internet_connected():
        return
    log_out("[NET] اینترنت قطع شد! در حال انتظار برای اتصال مجدد...")
    while not is_internet_connected():
        time.sleep(NET_CHECK_INTERVAL)
    log_out("[NET] اینترنت دوباره وصل شد! ادامه عملیات از همان نقطه...")
    time.sleep(random.uniform(1.5, 3.5))


class MyDotSession:
    def __init__(self, cookie_path: str):
        self.cookie_path = cookie_path
        self.cj = http.cookiejar.MozillaCookieJar(cookie_path)
        if os.path.exists(cookie_path):
            try:
                self.cj.load(ignore_discard=True, ignore_expires=True)
            except Exception:
                pass
        https_handler = urllib.request.HTTPSHandler(context=SSL_CONTEXT)
        cookie_handler = urllib.request.HTTPCookieProcessor(self.cj)
        self.opener = urllib.request.build_opener(https_handler, cookie_handler)

    def reset_cookies(self) -> None:
        self.cj.clear()
        if os.path.exists(self.cookie_path):
            try:
                os.remove(self.cookie_path)
            except Exception:
                pass

    def _get_csrf_token(self) -> str:
        for cookie in self.cj:
            if cookie.name in ("csrftoken", "csrf_token"):
                return cookie.value
        return ""

    def save_cookies(self) -> None:
        try:
            self.cj.save(ignore_discard=True, ignore_expires=True)
        except Exception:
            pass

    def call_api(self, endpoint: str, method: str = "GET", body: dict = None) -> dict:
        url = endpoint if endpoint.startswith("http") else (BASE_API + endpoint)

        while True:
            headers = {
                "Accept": "application/json, text/plain, */*",
                "User-Agent": "Mozilla/5.0 (Windows NT 6.1; Win64; x64) AppleWebKit/537.36 Chrome/109.0.0.0 Safari/537.36",
                "Origin": "https://mydot.one",
                "Referer": f"https://mydot.one/@{TARGET_USERNAME}",
            }
            csrf = self._get_csrf_token()
            if csrf:
                headers["X-CSRFToken"] = csrf

            data_bytes = None
            if method.upper() == "POST":
                headers["Content-Type"] = "application/json"
                data_bytes = json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")

            req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())

            try:
                with self.opener.open(req, timeout=25) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    self.save_cookies()
                    try:
                        parsed = json.loads(raw)
                    except Exception:
                        parsed = None
                    return {"code": resp.getcode(), "data": parsed, "raw": raw}

            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", errors="replace")
                self.save_cookies()
                try:
                    parsed = json.loads(raw)
                except Exception:
                    parsed = None
                return {"code": e.code, "data": parsed, "raw": raw}

            except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as net_err:
                log_out(f"[WARN] اختلال شبکه هنگام ارتباط با سرور ({net_err})")
                wait_for_internet()

    def _matches_target_account(self, user_obj: dict) -> bool:
        target = MY_USER.strip().lower()
        candidates = [
            str(user_obj.get("username") or "").strip().lower(),
            str(user_obj.get("email") or "").strip().lower(),
            str(user_obj.get("phone") or "").strip().lower(),
            str(user_obj.get("phone_number") or "").strip().lower(),
            str(user_obj.get("mobile") or "").strip().lower(),
        ]
        return target in [c for c in candidates if c]

    def ensure_login(self, force: bool = False) -> bool:
        if force:
            self.reset_cookies()
        elif os.path.exists(self.cookie_path):
            if (time.time() - os.path.getmtime(self.cookie_path)) < 43200:
                test = self.call_api("/auth/profile/", "GET")
                if test["code"] == 200 and isinstance(test.get("data"), dict):
                    pdata = test["data"]
                    uobj = pdata.get("user") if isinstance(pdata.get("user"), dict) else pdata
                    active_user = uobj.get("username") or "?"
                    if self._matches_target_account(uobj):
                        log_out(f"[AUTH] نشست قبلی فعال و معتبر است (@{active_user}).")
                        return True
                    self.reset_cookies()

        log_out(f"[AUTH] در حال لاگین به مای‌دات با حساب ({MY_USER})...")
        login_res = self.call_api("/auth/login/", "POST", {
            "identifier": MY_USER,
            "password": MY_PASS,
        })

        if login_res["code"] == 200:
            log_out("[OK] ورود با موفقیت انجام شد.")
            return True

        log_out(f"[ERR] خطا در لاگین: کد {login_res['code']} | پاسخ: {login_res['raw']}")
        return False


# ======================= ۴. خواندن لیست کاربران و پست‌های فید =======================

def extract_user_obj(row: dict) -> dict:
    if not isinstance(row, dict):
        return {}
    for key in ("follower", "following", "user", "target", "profile"):
        nested = row.get(key)
        if isinstance(nested, dict) and nested.get("id") and nested.get("username"):
            return nested
    if row.get("id") and row.get("username"):
        return row
    return {}


def fetch_target_list_page(
    session: MyDotSession,
    target_username: str,
    list_type: str,
    state: dict,
    history: set,
) -> tuple:
    """دریافت صفحه بعدی از /auth/{username}/followers/ یا /following/"""
    if state.get("target_username") != target_username:
        state.clear()
        state["target_username"] = target_username
        save_state(state)

    state_url_key = f"next_url_{list_type}"
    next_url = state.get(state_url_key)
    endpoint = next_url if next_url else f"/auth/{target_username}/{list_type}/?page_size=50"

    res = session.call_api(endpoint, "GET")
    if res["code"] == 401:
        session.ensure_login(force=True)
        res = session.call_api(endpoint, "GET")

    if res["code"] == 429:
        wait_sec = extract_throttle_seconds(res)
        sleep_with_countdown(wait_sec, reason="محدودیت نرخ هنگام دریافت لیست کاربران")
        res = session.call_api(endpoint, "GET")

    if res["code"] != 200 or res["data"] is None:
        log_out(f"[WARN] خطا در دریافت لیست {list_type} (کد {res['code']}): {str(res['raw'])[:180]}")
        return [], False

    data = res["data"]
    if isinstance(data, dict):
        rows = data.get("results") or []
        new_next = data.get("next")
    elif isinstance(data, list):
        rows = data
        new_next = None
    else:
        rows = []
        new_next = None

    users = []
    seen = set()
    for row in rows:
        u = extract_user_obj(row)
        if not u:
            continue
        uid = str(u["id"])
        uname = u.get("username") or "User"

        if u.get("is_following") is True:
            save_to_history(uid, history)
            continue

        if uname.lower() != MY_USER.lower() and uid not in history and uid not in seen:
            seen.add(uid)
            users.append((uid, uname))

    if new_next:
        state[state_url_key] = new_next
        has_more = True
    else:
        state[state_url_key] = None
        has_more = False

    save_state(state)
    return users, has_more


def fetch_feed_posts(session: MyDotSession) -> list:
    """دریافت پست‌های جدید از ترند و فید برای لایک"""
    endpoints = [
        "/dots/media/trending/?limit=30",
        "/feed/following/?limit=30",
    ]
    random.shuffle(endpoints)

    posts = []
    seen_ids = set()

    for ep in endpoints:
        res = session.call_api(ep, "GET")
        if res["code"] == 401:
            session.ensure_login(force=True)
            res = session.call_api(ep, "GET")
        if res["code"] == 429:
            wait_sec = extract_throttle_seconds(res)
            sleep_with_countdown(wait_sec, reason="محدودیت نرخ هنگام دریافت پست‌ها")
            res = session.call_api(ep, "GET")

        if res["code"] != 200 or not isinstance(res["data"], dict):
            continue

        for item in res["data"].get("results") or []:
            if not isinstance(item, dict):
                continue

            repost_obj = item.get("repost_of")
            if isinstance(repost_obj, dict):
                target_dot_id = str(repost_obj.get("id") or "").strip()
                target_item = repost_obj
            elif isinstance(repost_obj, str) and repost_obj.strip() and not repost_obj.strip().startswith("{"):
                target_dot_id = repost_obj.strip()
                target_item = item
            else:
                target_dot_id = str(item.get("id") or "").strip()
                target_item = item

            if not target_dot_id or target_dot_id.startswith("{") or target_dot_id in seen_ids:
                continue
            if target_item.get("is_sensitive") or item.get("is_sensitive"):
                continue

            author = target_item.get("author") or target_item.get("user") or item.get("author") or item.get("user") or {}
            author_uname = str(author.get("username") or "User")
            if author_uname.lower() == MY_USER.lower():
                continue

            seen_ids.add(target_dot_id)
            posts.append({
                "id": target_dot_id,
                "author_username": author_uname,
                "viewer_context": target_item.get("viewer_context") or item.get("viewer_context") or {},
            })

    random.shuffle(posts)
    return posts


# ======================= ۵. اجرای لایک پست =======================

def is_throttled_response(res: dict) -> bool:
    raw = (res.get("raw") or "").lower()
    return res.get("code") == 429 or "throttled" in raw or "expected available in" in raw


def perform_like_post(
    session: MyDotSession,
    post: dict,
    liked_set: set,
) -> str:
    """خروجی: 'ok' | 'skip'"""
    dot_id = post["id"]
    uname = post["author_username"]
    vc = post.get("viewer_context") or {}

    if dot_id in liked_set or vc.get("is_liked"):
        save_id_file(LIKED_FILE, dot_id, liked_set)
        return "skip"

    while True:
        res = session.call_api(f"/dots/{dot_id}/like/", "POST", {})
        if is_throttled_response(res):
            wait_sec = extract_throttle_seconds(res)
            log_out(f"[THROTTLE] پیام سرور: {(res.get('raw') or '').strip()}")
            sleep_with_countdown(wait_sec, reason="محدودیت نرخ سرور (Throttled)")
            continue
        if res["code"] == 401:
            log_out("[AUTH] سشن منقضی شد. در حال تمدید لاگین...")
            session.ensure_login(force=True)
            continue
        break

    if res["code"] in (200, 201, 204):
        save_id_file(LIKED_FILE, dot_id, liked_set)
        log_out(f"[LIKE] پست @{uname} (ID: {dot_id[:8]}...) با موفقیت لایک شد!")
        return "ok"

    save_id_file(LIKED_FILE, dot_id, liked_set)
    return "skip"


# ======================= ۶. توابع انتظار انسانی و Throttle =======================

def human_sleep(min_sec: float, max_sec: float, label: str = "") -> None:
    delay = round(random.uniform(min_sec, max_sec), 1)
    if label:
        log_out(f"[WAIT] {label} ({delay} ثانیه)...")
    time.sleep(delay)


def sleep_with_countdown(total_seconds: int, reason: str = "محدودیت نرخ سرور") -> None:
    resume_time = datetime.datetime.now() + datetime.timedelta(seconds=total_seconds)
    log_out(
        f"[PAUSE] {reason} | توقف به مدت {total_seconds} ثانیه "
        f"(شروع مجدد در ساعت {resume_time.strftime('%H:%M:%S')})"
    )

    remaining = total_seconds
    while remaining > 0:
        step = min(60, remaining)
        time.sleep(step)
        remaining -= step
        if remaining > 0:
            mins = remaining // 60
            secs = remaining % 60
            log_out(f"[WAIT] زمان باقی‌مانده تا ادامه عملیات: {mins} دقیقه و {secs} ثانیه...")


def extract_throttle_seconds(res: dict) -> int:
    jitter = random.randint(2, 5)
    data = res.get("data")
    if isinstance(data, dict) and data.get("retry_after") is not None:
        try:
            return int(float(data["retry_after"])) + jitter
        except (ValueError, TypeError):
            pass

    raw_text = res.get("raw") or ""
    match = re.search(r"Expected available in\s+(\d+(?:\.\d+)?)\s+seconds?", raw_text, re.IGNORECASE)
    if match:
        return int(float(match.group(1))) + jitter
    return 30 + jitter


# ======================= ۷. اجرای تک‌نسخه‌ای و راه‌اندازی اولیه =======================

_mutex_handle = None


def acquire_single_instance() -> bool:
    """جلوگیری از اجرای همزمان دو نسخه."""
    global _mutex_handle
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        _mutex_handle = k32.CreateMutexW(None, False, "Local\\MyDotBotSingleInstance")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def first_time_setup() -> None:
    """ساخت config.json (در صورت نبودن)، باز کردن در نوت‌پد و راهنمایی کاربر."""
    if not os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(CONFIG_TEMPLATE, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    log_out(f"[SETUP] لطفاً فایل تنظیمات را کامل کنید: {CONFIG_FILE}")
    if sys.platform == "win32":
        try:
            subprocess.Popen(["notepad.exe", CONFIG_FILE])
        except Exception:
            pass
        text = (
            "The settings file was opened in Notepad.\n\n"
            "Fill in your password (and check the username and the target page), "
            "keep the quotation marks, save the file, then start MyDot Bot again."
        )
        if CONFIG_BROKEN:
            text = (
                "The settings file could not be read (a quote or comma is probably missing).\n\n"
                "Fix it in Notepad, save, then start MyDot Bot again."
            )
        try:
            ctypes.windll.user32.MessageBoxW(0, text, "MyDot Bot", 0x40)
        except Exception:
            pass


# ======================= ۸. حلقه اصلی اجرای چرخشی ۲۴ ساعته =======================

def main():
    if not acquire_single_instance():
        return

    if not MY_USER or not MY_PASS or not TARGET_USERNAME:
        first_time_setup()
        return

    set_windows_keep_awake(True)

    try:
        history = load_history()
        liked_set = load_id_file(LIKED_FILE)
        state = load_state()

        session_follows = 0
        session_likes = 0
        session_skipped = 0

        actions_since_break = 0
        next_break_target = random.randint(BREAK_EVERY_MIN, BREAK_EVERY_MAX)
        start_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        log_out(f"[START] شروع ربات چرخشی انسانی (فالو + لایک) از پیج @{TARGET_USERNAME}")
        log_out(f"[STATS] وضعیت اولیه -> فالوهای ۲۴ ساعت اخیر: {get_24h_count()} | کل فالوها: {len(history)}")

        wait_for_internet()
        session = MyDotSession(COOKIE_FILE)

        while not session.ensure_login():
            log_out("[RETRY] تلاش مجدد برای لاگین تا ۳۰ ثانیه دیگر...")
            time.sleep(30)

        list_idx = 0
        user_queue = []
        post_queue = []
        cycle_idx = 0

        while True:
            try:
                current_action = ACTION_CYCLE[cycle_idx % len(ACTION_CYCLE)]
                action_succeeded = False

                # -------------------- ۱. نوبت فالو --------------------
                if current_action == "follow":
                    while not user_queue:
                        current_list = TARGET_LISTS[list_idx % len(TARGET_LISTS)]
                        list_label = "دنبال‌کنندگان (Followers)" if current_list == "followers" else "دنبال‌شوندگان (Following)"
                        log_out(f"[FETCH] در حال دریافت صفحه بعدی از {list_label} پیج @{TARGET_USERNAME}...")
                        user_queue, has_more = fetch_target_list_page(
                            session, TARGET_USERNAME, current_list, state, history
                        )
                        if not user_queue:
                            if not has_more:
                                log_out(f"[SWITCH] انتهای لیست {current_list}؛ جابه‌جایی به لیست بعدی...")
                                list_idx += 1
                                time.sleep(random.uniform(3, 6))
                            else:
                                time.sleep(random.uniform(1.0, 2.0))

                    while user_queue:
                        uid, uname = user_queue.pop(0)
                        if uid in history:
                            continue

                        if random.random() < PROFILE_VIEW_CHANCE:
                            session.call_api(f"/dots/user/{uid}/?limit=5", "GET")
                            time.sleep(random.uniform(0.9, 2.3))

                        log_out(f"[FOLLOW] [چرخه: فالو] در حال فالو کردن @{uname} (ID: {uid})...")
                        res = session.call_api("/auth/follow/", "POST", {"target_id": uid})
                        code = res["code"]
                        raw = res["raw"] or ""

                        if code in (200, 201):
                            session_follows += 1
                            save_to_history(uid, history)
                            record_successful_follow()
                            log_out(f"[OK] @{uname} با موفقیت فالو شد!")
                            action_succeeded = True
                            break

                        elif is_throttled_response(res):
                            user_queue.insert(0, (uid, uname))
                            wait_sec = extract_throttle_seconds(res)
                            log_out(f"[THROTTLE] پیام سرور: {raw.strip()}")
                            sleep_with_countdown(wait_sec, reason="محدودیت نرخ سرور (Throttled)")

                        elif code == 401:
                            user_queue.insert(0, (uid, uname))
                            log_out("[AUTH] سشن منقضی شد. در حال تمدید لاگین...")
                            session.ensure_login(force=True)

                        elif code in (400, 403):
                            session_skipped += 1
                            save_to_history(uid, history)
                            log_out(f"[SKIP] کاربر @{uname} غیرقابل فالو یا از قبل فالو بود و رد شد (کد: {code})")
                            time.sleep(random.uniform(MIN_SKIP_DELAY, MAX_SKIP_DELAY))

                        else:
                            log_out(f"[ERR] خطای موقت سرور (کد {code}): {raw[:150]} | صبر ۱۵ ثانیه...")
                            time.sleep(15)

                # -------------------- ۲. نوبت لایک --------------------
                elif current_action == "like":
                    if not post_queue:
                        post_queue = fetch_feed_posts(session)

                    while post_queue:
                        post = post_queue.pop(0)
                        if post["id"] in liked_set:
                            continue
                        log_out(f"[LIKE] [چرخه: لایک] بررسی پست @{post['author_username']}...")
                        status = perform_like_post(session, post, liked_set)
                        if status == "ok":
                            session_likes += 1
                            action_succeeded = True
                            break
                        time.sleep(random.uniform(MIN_SKIP_DELAY, MAX_SKIP_DELAY))

                # حرکت به مرحله بعدی چرخه
                cycle_idx += 1

                if action_succeeded:
                    actions_since_break += 1
                    log_out(
                        f"[STATS] گزارش چرخه | فالو: {session_follows} (۲۴س: {get_24h_count()}) | "
                        f"لایک: {session_likes}"
                    )

                    if actions_since_break >= next_break_target:
                        actions_since_break = 0
                        next_break_target = random.randint(BREAK_EVERY_MIN, BREAK_EVERY_MAX)
                        human_sleep(
                            BREAK_DURATION_MIN,
                            BREAK_DURATION_MAX,
                            label="استراحت طبیعی بین دسته‌ها (رفتار انسانی)"
                        )
                    else:
                        human_sleep(MIN_FOLLOW_DELAY, MAX_FOLLOW_DELAY, label="مکث طبیعی تا حرکت بعدی چرخه")
                else:
                    time.sleep(random.uniform(1.5, 3.0))

            except KeyboardInterrupt:
                log_out("\n[STOP] توقف دستی توسط کاربر.")
                log_out(
                    f"[REPORT] گزارش نهایی نشست (از {start_time}):\n"
                    f"   • فالوهای موفق این نشست: {session_follows} (۲۴ ساعت گذشته: {get_24h_count()})\n"
                    f"   • لایک‌های موفق: {session_likes}\n"
                    f"   • کاربران رد شده: {session_skipped}\n"
                    f"   • مجموع کل تاریخچه فالو: {len(history)}"
                )
                break
            except Exception as e:
                log_out(f"[WARN] خطای غیرمنتظره: {e} | ادامه عملیات پس از ۱۰ ثانیه...")
                time.sleep(10)
    finally:
        set_windows_keep_awake(False)


if __name__ == "__main__":
    try:
        main()
    except Exception as fatal:
        log_out(f"[FATAL] {fatal}")
