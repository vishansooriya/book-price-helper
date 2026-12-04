import asyncio
from functools import wraps
import json
import os
import secrets
import subprocess
import threading
import time
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)
import requests

from sync_to_sheet import (
    WEBHOOK_URL,
    add_book_to_sheet,
    add_store_to_sheet,
    mark_book_bought,
    sync_results_to_sheet,
)

app = Flask(__name__)
app.secret_key = (
    os.environ.get("SHELFVIBE_SECRET_KEY") or secrets.token_hex(32)
)
APP_PASSCODE = os.environ.get("SHELFVIBE_PASSCODE", "")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_FILE = os.path.join(BASE_DIR, "results.json")
KEYS_FILE = os.path.join(BASE_DIR, "api_keys.json")
DEFAULT_MODEL = "gemini-3.5-flash-lite"

stop_requested = threading.Event()
run_lock = threading.Lock()


def login_required(fn):
  @wraps(fn)
  def wrapper(*args, **kwargs):
    if not APP_PASSCODE:
      return fn(*args, **kwargs)
    if session.get("authenticated"):
      return fn(*args, **kwargs)
    if request.path.startswith("/api/"):
      return jsonify({"ok": False, "error": "Authentication required"}), 401
    return redirect(url_for("login"))

  return wrapper


KNOWN_STORE_META = {
    "amazon.in": {"url": "https://www.amazon.in", "currency": "INR"},
    "amazon.com": {"url": "https://www.amazon.com", "currency": "USD"},
    "Simon & Schuster India": {
        "url": "https://www.simonandschuster.co.in",
        "currency": "INR",
    },
    "Sapna Infoway Pvt Ltd.": {
        "url": "https://www.sapnaonline.com",
        "currency": "INR",
    },
    "CommonFolks": {"url": "https://www.commonfolks.in", "currency": "INR"},
    "Books Kinokuniya": {
        "url": "https://singapore.kinokuniya.com",
        "currency": "SGD",
    },
    "Books Kinokuniya UAE": {
        "url": "https://uae.kinokuniya.com",
        "currency": "AED",
    },
    "AbeBooks": {"url": "https://www.abebooks.com", "currency": "USD"},
    "BookScouter": {"url": "https://bookscouter.com", "currency": "USD"},
    "Just Great Books": {
        "url": "https://www.justgreatbooks.com",
        "currency": "USD",
    },
    "Flatiron Books": {
        "url": "https://us.macmillan.com/flatironbooks",
        "currency": "USD",
    },
    "Half Price Books": {"url": "https://www.hpb.com", "currency": "USD"},
    "Alibris": {"url": "https://www.alibris.com", "currency": "USD"},
    "Thriftbooks": {"url": "https://www.thriftbooks.com", "currency": "USD"},
    "TINO Books": {"url": "https://tinobooks.com", "currency": "USD"},
    "Boom Metro Vietnam": {"url": "https://boommetro.com", "currency": "VND"},
    "Fictionary": {"url": "https://fictionary.com", "currency": "USD"},
    "Books Mandala": {"url": "https://booksmandala.com", "currency": "NPR"},
    "Bedford Books": {"url": "https://www.bedfordbooks.com", "currency": "USD"},
    "Liberty Bookstore": {
        "url": "https://www.libertybookstore.com",
        "currency": "USD",
    },
}


def send_windows_notification(title: str, message: str) -> None:
  safe_title = title.replace("'", "''")
  safe_msg = message.replace("'", "''")
  ps_script = (
      "[Windows.UI.Notifications.ToastNotificationManager,"
      " Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
      " $template ="
      " [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
      " $textNodes = $template.GetElementsByTagName('text');"
      f" $textNodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}'))"
      " > $null;"
      f" $textNodes.Item(1).AppendChild($template.CreateTextNode('{safe_msg}'))"
      " > $null; $toast ="
      " [Windows.UI.Notifications.ToastNotification]::new($template);"
      " [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Book"
      " Price Helper').Show($toast);"
  )
  try:
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-WindowStyle",
            "Hidden",
            "-Command",
            ps_script,
        ],
        timeout=8,
        check=False,
    )
  except Exception:
    pass


def load_api_keys() -> list:
  keys = []
  if os.path.exists(KEYS_FILE):
    try:
      with open(KEYS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
        if isinstance(data, list):
          keys = data
    except Exception:
      keys = []

  env_path = os.path.join(BASE_DIR, ".env")
  env_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or ""
  if os.path.exists(env_path):
    with open(env_path, "r", encoding="utf-8") as ef:
      for line in ef:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
          k, v = line.split("=", 1)
          if k.strip() in ("GOOGLE_API_KEY", "GEMINI_API_KEY"):
            env_key = v.strip().strip('"').strip("'")

  if env_key and not any(item.get("key") == env_key for item in keys):
    keys.insert(0, {"label": "Account 1 (.env)", "key": env_key})
    save_api_keys(keys)

  return keys


def save_api_keys(keys: list) -> None:
  with open(KEYS_FILE, "w", encoding="utf-8") as f:
    json.dump(keys, f, indent=2)


def mask_keys_list(keys: list) -> list:
  out = []
  for k in keys:
    raw = k.get("key", "")
    masked = (raw[:6] + "..." + raw[-4:]) if len(raw) > 10 else "****"
    out.append({"label": k.get("label", "Account"), "masked": masked})
  return out


def lookup_paperback_isbn(title: str, author: str = "") -> dict:
  q_title = (title or "").strip()
  q_author = (author or "").strip()
  if not q_title:
    return {"ok": False, "isbn": "", "source": ""}

  try:
    params = {"title": q_title, "limit": 5}
    if q_author:
      params["author"] = q_author
    r = requests.get(
        "https://openlibrary.org/search.json", params=params, timeout=8
    )
    docs = (r.json() or {}).get("docs") or []
    for doc in docs:
      isbns = doc.get("isbn") or []
      isbn13s = [x for x in isbns if len(str(x).replace("-", "")) == 13]
      if isbn13s:
        return {"ok": True, "isbn": str(isbn13s[0]), "source": "OpenLibrary"}
      if isbns:
        return {"ok": True, "isbn": str(isbns[0]), "source": "OpenLibrary"}
  except Exception:
    pass

  try:
    q = f"intitle:{q_title}" + (f" inauthor:{q_author}" if q_author else "")
    r = requests.get(
        "https://www.googleapis.com/books/v1/volumes",
        params={"q": q, "maxResults": 5},
        timeout=8,
    )
    items = (r.json() or {}).get("items") or []
    for item in items:
      vol = item.get("volumeInfo") or {}
      ids = vol.get("industryIdentifiers") or []
      for ident in ids:
        if ident.get("type") == "ISBN_13" and ident.get("identifier"):
          return {
              "ok": True,
              "isbn": ident["identifier"],
              "source": "Google Books",
          }
      for ident in ids:
        if ident.get("identifier"):
          return {
              "ok": True,
              "isbn": ident["identifier"],
              "source": "Google Books",
          }
  except Exception:
    pass

  return {"ok": False, "isbn": "", "source": "Not found"}


def detect_currency(website: str, country: str, store_name: str) -> str:
  w = (website or "").lower()
  c = (country or "").lower()
  if store_name in KNOWN_STORE_META:
    return KNOWN_STORE_META[store_name]["currency"]
  if ".lk" in w or "sri lanka" in c:
    return "LKR"
  if ".in" in w or "india" in c:
    return "INR"
  if "uae" in w or ".ae" in w or "united arab emirates" in c:
    return "AED"
  if ".vn" in w or "vietnam" in c:
    return "VND"
  if "mandala" in w or ".np" in w or "nepal" in c:
    return "NPR"
  if ".co.uk" in w or "uk" in c:
    return "GBP"
  return "USD"


def normalize_url(raw_url: str) -> str:
  u = (raw_url or "").strip()
  if not u:
    return ""
  if not u.startswith(("http://", "https://")):
    u = "https://" + u
  return u


def get_live_rate_to_lkr(currency: str) -> dict:
  cur = (currency or "LKR").upper().strip()
  if cur == "LKR":
    return {"ok": True, "currency": "LKR", "rate": 1.0, "source": "Local LKR (1:1)"}
  try:
    r = requests.get(f"https://open.er-api.com/v6/latest/{cur}", timeout=10)
    data = r.json()
    rates = data.get("rates") or {}
    if "LKR" in rates:
      return {
          "ok": True,
          "currency": cur,
          "rate": round(float(rates["LKR"]), 4),
          "source": f"Live FX ({data.get('time_last_update_utc', 'today')[:16]})",
      }
  except Exception:
    pass

  fallback = {
      "INR": 3.5823,
      "USD": 300.0,
      "AED": 81.7,
      "GBP": 385.0,
      "SGD": 225.0,
      "NPR": 2.24,
      "VND": 0.012,
  }
  return {
      "ok": True,
      "currency": cur,
      "rate": fallback.get(cur, 1.0),
      "source": "Fallback rate (offline)",
  }


def load_saved_results():
  if not os.path.exists(RESULTS_FILE):
    return []
  try:
    with open(RESULTS_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
      return data if isinstance(data, list) else []
  except Exception:
    return []


def save_results(results):
  with open(RESULTS_FILE, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2, ensure_ascii=False)


def parse_agent_json(final_text: str) -> dict:
  cleaned = (final_text or "").strip()
  if "```" in cleaned:
    for p in cleaned.split("```"):
      p_clean = p.replace("json", "", 1).strip()
      if p_clean.startswith("{"):
        cleaned = p_clean
        break
  start = cleaned.find("{")
  end = cleaned.rfind("}")
  if start != -1 and end != -1:
    try:
      return json.loads(cleaned[start : end + 1])
    except Exception:
      return {}
  return {}


async def run_browser_price_check(
    book, store_name, store_url, currency, rate, model_name, api_key, watchlist
):
  from browser_use import Agent, Browser, ChatGoogle  # type: ignore

  if stop_requested.is_set():
    raise RuntimeError("STOPPED_BY_USER: Stop requested before starting agent.")

  title = book["title"]
  isbn = book.get("isbn", "")
  author = book.get("author", "")
  query_text = f"ISBN '{isbn}' or title '{title}'" + (
      f" by {author}" if author else ""
  )

  watch_lines = "\n".join(
      f"- Row {w['row']}: {w['title']}"
      + (f" (ISBN: {w['isbn']})" if w.get("isbn") else "")
      for w in watchlist[:40]
      if int(w["row"]) != int(book["row"])
  )

  bonus_instruction = ""
  if watch_lines:
    bonus_instruction = (
        "\nBONUS WATCHLIST CHECK (NO EXTRA CLICKS): While looking at the search"
        " results or product page for the main book above, if ANY of these"
        " other wanted books appear clearly on the current page with an exact"
        " standalone physical price, include them in 'extra_matches' without"
        f" opening extra pages:\n{watch_lines}\n"
    )

  task = (
      f"Go to {store_url} and search for {query_text}. "
      "Do NOT call js() or cdp() to inspect DOM/HTML; use standard browser"
      " input/click actions or navigate directly to the site's search URL (for"
      f" example on OpenCart/luminex.lk, use {store_url}/index.php?route=product/search&search=...). "
      "Find a standalone physical book listing ONLY (strictly IGNORE Kindle"
      " eBooks, Audiobooks, Audible, and multi-part box sets unless asked). "
      "Check Paperback price first if available, and also check Hardback price"
      " if available. "
      "Prefer Paperback, EXCEPT if Hardback is cheaper than Paperback (or"
      " Paperback is unavailable and Hardback is available), select Hardback"
      " and set is_hardback=true. "
      f"{bonus_instruction}"
      "Return ONLY valid JSON with keys: "
      "found (bool), format ('Paperback' or 'Hardback' or ''), is_hardback"
      f" (bool), raw_price (number or null), currency ('{currency}'),"
      " matched_title (str), notes (str), extra_matches (list of objects with"
      " keys: row (int), title (str), format (str), is_hardback (bool),"
      " raw_price (number))."
  )

  llm = ChatGoogle(model=model_name, api_key=api_key)
  browser = Browser("chromium")
  agent = Agent(task=task, llm=llm, browser=browser)

  async def _on_step_end(agent_instance):
    if stop_requested.is_set():
      raise RuntimeError("STOPPED_BY_USER: Stop requested by user.")

  try:
    history = await agent.run(max_steps=20, on_step_end=_on_step_end)
  except TypeError:
    history = await agent.run(max_steps=20)
  finally:
    try:
      await browser.close()
    except Exception:
      pass

  if stop_requested.is_set():
    raise RuntimeError("STOPPED_BY_USER: Stop requested by user.")

  err_str = " ".join(str(e) for e in (history.errors() or []) if e)
  if "STOPPED_BY_USER" in err_str:
    raise RuntimeError("STOPPED_BY_USER: Stop requested by user.")

  final_raw = (history.final_result() or "").strip()

  if (
      "429" in err_str
      or "RESOURCE_EXHAUSTED" in err_str
      or "Quota exceeded" in err_str
  ):
    raise RuntimeError("QUOTA_429: " + err_str[:240])
  if (
      "503" in err_str
      or "UNAVAILABLE" in err_str
      or "ModelUnavailableError" in err_str
      or "high demand" in err_str.lower()
  ):
    raise RuntimeError("OVERLOAD_503: " + err_str[:240])
  if (
      "401" in err_str
      or "403" in err_str
      or "UNAUTHENTICATED" in err_str
      or "PERMISSION_DENIED" in err_str
      or "service account" in err_str.lower()
  ):
    raise RuntimeError(
        "AUTH_401: Invalid or disabled API key — " + err_str[:240]
    )
  if "404" in err_str or "NOT_FOUND" in err_str:
    raise RuntimeError("MODEL_404: " + err_str[:240])
  if not final_raw and err_str:
    raise RuntimeError("AGENT_ERROR: Search did not complete — " + err_str[:240])

  parsed = parse_agent_json(final_raw)
  if not parsed and err_str:
    raise RuntimeError(
        "AGENT_ERROR: No valid result returned — " + err_str[:240]
    )

  def build_entry(row_num, b_title, b_isbn, item_dict, is_bonus=False):
    raw_p = item_dict.get("raw_price")
    det_cur = (item_dict.get("currency") or currency).upper()
    is_hb = bool(item_dict.get("is_hardback", False))
    fmt = item_dict.get("format") or ("Hardback" if is_hb else "Paperback")
    lkr_p = None
    if raw_p is not None:
      p_num = float(raw_p)
      lkr_p = (
          round(p_num, 2) if det_cur == "LKR" else round(p_num * float(rate), 2)
      )

    note_text = item_dict.get("notes", "")
    if is_bonus:
      note_text = f"[Bonus match seen while searching '{title}'] {note_text}".strip()

    return {
        "row": int(row_num),
        "title": b_title,
        "isbn": b_isbn,
        "store": store_name,
        "store_url": store_url,
        "found": bool(item_dict.get("found", raw_p is not None)),
        "format": fmt,
        "is_hardback": is_hb,
        "raw_price": raw_p,
        "currency": det_cur,
        "lkr_price": lkr_p,
        "matched_title": item_dict.get("matched_title", b_title),
        "notes": note_text,
    }

  main_res = build_entry(book["row"], title, isbn, parsed, is_bonus=False)

  bonus_results = []
  watch_by_row = {int(w["row"]): w for w in watchlist}
  for extra in parsed.get("extra_matches") or []:
    try:
      e_row = int(extra.get("row"))
      if (
          e_row in watch_by_row
          and e_row != int(book["row"])
          and extra.get("raw_price") is not None
      ):
        w_book = watch_by_row[e_row]
        bonus_results.append(
            build_entry(
                e_row,
                w_book["title"],
                w_book.get("isbn", ""),
                extra,
                is_bonus=True,
            )
        )
    except Exception:
      continue

  return main_res, bonus_results


LOGIN_HTML = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ShelfVibe — Unlock</title>
  <style>
    body {
      font-family: "Plus Jakarta Sans", "Segoe UI", system-ui, sans-serif;
      background: #070913; color: #f8fafc; display: grid; place-items: center;
      min-height: 100vh; margin: 0; padding: 16px;
    }
    .box {
      background: rgba(18, 23, 42, 0.88); border: 1px solid rgba(148, 163, 184, 0.22);
      border-radius: 22px; padding: 28px; width: 100%; max-width: 380px;
      box-shadow: 0 20px 45px rgba(0, 0, 0, 0.65);
    }
    h2 { margin: 0 0 8px; font-size: 22px; }
    p { color: #94a3b8; font-size: 13.5px; margin: 0 0 16px; line-height: 1.5; }
    input {
      width: 100%; padding: 10px 12px; border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.25); background: #090d1a;
      color: #fff; font-size: 14px; margin-bottom: 12px; box-sizing: border-box;
    }
    button {
      width: 100%; padding: 10px 14px; border: none; border-radius: 12px;
      background: linear-gradient(125deg, #a855f7 0%, #ec4899 50%, #06b6d4 100%);
      color: #fff; font-weight: 700; font-size: 14px; cursor: pointer;
    }
    .err { color: #fb7185; font-size: 13px; margin-bottom: 10px; font-weight: 600; }
  </style>
</head>
<body>
  <form class="box" method="POST">
    <h2>ShelfVibe Private Access</h2>
    <p>Enter your passcode to unlock your personal book & price checker.</p>
    {% if error %}<div class="err">{{ error }}</div>{% endif %}
    <input type="password" name="passcode" placeholder="Enter passcode" autofocus required />
    <button type="submit">Unlock ShelfVibe</button>
  </form>
</body>
</html>
"""


HTML_PAGE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ShelfVibe Studio — Book Price & Library Playground</title>
  <style>
    :root {
      --bg: #070913;
      --panel: rgba(18, 23, 42, 0.72);
      --panel-hover: rgba(27, 35, 62, 0.9);
      --border: rgba(148, 163, 184, 0.16);
      --border-glow: rgba(168, 85, 247, 0.45);
      --text: #f8fafc;
      --muted: #94a3b8;
      --vibe-1: #a855f7;
      --vibe-2: #ec4899;
      --vibe-3: #06b6d4;
      --vibe-4: #10b981;
      --grad: linear-gradient(125deg, #a855f7 0%, #ec4899 50%, #06b6d4 100%);
      --grad-mint: linear-gradient(125deg, #10b981 0%, #06b6d4 100%);
      --grad-fire: linear-gradient(125deg, #f43f5e 0%, #fb923c 100%);
    }

    * { box-sizing: border-box; }

    body {
      font-family: "Plus Jakarta Sans", "Inter", "Segoe UI", system-ui, sans-serif;
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--text);
      overflow-x: hidden;
    }

    .aura-wrap { position: fixed; inset: 0; z-index: 0; pointer-events: none; overflow: hidden; }
    .aura {
      position: absolute; border-radius: 50%; filter: blur(95px); opacity: 0.34;
      animation: floatBlob 14s ease-in-out infinite alternate;
    }
    .aura-1 { width: 420px; height: 420px; top: -80px; left: -60px; background: #9333ea; }
    .aura-2 { width: 380px; height: 380px; top: 18%; right: -80px; background: #06b6d4; animation-delay: -4s; }
    .aura-3 { width: 360px; height: 360px; bottom: -100px; left: 28%; background: #ec4899; animation-delay: -8s; }

    @keyframes floatBlob {
      0% { transform: translate(0, 0) scale(1); }
      50% { transform: translate(28px, -22px) scale(1.08); }
      100% { transform: translate(-20px, 18px) scale(0.96); }
    }

    .app-shell { position: relative; z-index: 1; }

    .topnav {
      position: sticky; top: 12px; z-index: 120; max-width: 1200px; margin: 12px auto 0;
      padding: 10px 16px; border-radius: 999px; backdrop-filter: blur(22px);
      background: rgba(15, 20, 38, 0.78); border: 1px solid rgba(255, 255, 255, 0.12);
      box-shadow: 0 18px 40px -12px rgba(0, 0, 0, 0.65);
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    }

    .brand { display: flex; align-items: center; gap: 10px; font-weight: 800; font-size: 16px; letter-spacing: -0.02em; }
    .pulse-dot {
      width: 10px; height: 10px; border-radius: 50%; background: var(--vibe-4);
      box-shadow: 0 0 12px var(--vibe-4); animation: pulseGlow 2s infinite;
    }
    @keyframes pulseGlow {
      0%, 100% { transform: scale(1); opacity: 1; }
      50% { transform: scale(1.35); opacity: 0.65; }
    }
    .vibe-tag {
      background: var(--grad); color: #fff; font-size: 10.5px; font-weight: 800;
      padding: 3px 9px; border-radius: 999px; letter-spacing: 0.06em; text-transform: uppercase;
    }

    .nav-links { display: flex; flex-wrap: wrap; gap: 5px; }
    .nav-btn {
      background: transparent; color: #cbd5e1; border: 1px solid transparent;
      padding: 7px 13px; border-radius: 999px; font-size: 12.5px; font-weight: 700;
      cursor: pointer; transition: all 0.2s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .nav-btn:hover { color: #fff; background: rgba(255, 255, 255, 0.08); border-color: rgba(255, 255, 255, 0.12); transform: translateY(-1px); }
    .nav-btn.active { background: var(--grad); color: #fff; box-shadow: 0 6px 20px rgba(168, 85, 247, 0.45); transform: translateY(-1px); }

    .container { max-width: 1200px; margin: 18px auto 0; padding: 0 16px 60px; }

    .card {
      background: var(--panel); backdrop-filter: blur(20px); border: 1px solid var(--border);
      border-radius: 24px; padding: 22px; margin-bottom: 18px;
      box-shadow: 0 20px 45px -20px rgba(0, 0, 0, 0.65);
      transition: border-color 0.25s ease;
    }
    .card:hover { border-color: rgba(168, 85, 247, 0.3); }

    .page-title {
      margin: 0 0 6px; font-size: 26px; font-weight: 800; letter-spacing: -0.03em;
      background: var(--grad); -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    }
    .sub { color: var(--muted); font-size: 14px; line-height: 1.55; margin-bottom: 18px; }

    .stats-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 20px; }
    .stat-box {
      background: rgba(255, 255, 255, 0.03); border: 1px solid var(--border);
      border-radius: 20px; padding: 18px; position: relative; overflow: hidden;
      transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1), border-color 0.22s ease;
    }
    .stat-box:hover { transform: translateY(-4px) scale(1.01); border-color: var(--border-glow); }
    .stat-box::before { content: ""; position: absolute; inset: 0 0 auto 0; height: 3px; background: var(--grad); }
    .stat-num { font-size: 30px; font-weight: 800; letter-spacing: -0.03em; color: #fff; }
    .stat-label { font-size: 12.5px; font-weight: 600; color: var(--muted); margin-top: 4px; }

    .quick-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; }
    .quick-card {
      background: rgba(255, 255, 255, 0.03); border: 1px solid var(--border);
      border-radius: 20px; padding: 18px; display: flex; flex-direction: column;
      justify-content: space-between; gap: 14px; transition: all 0.24s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .quick-card:hover {
      transform: translateY(-4px); background: var(--panel-hover);
      border-color: var(--border-glow); box-shadow: 0 16px 32px -12px rgba(168, 85, 247, 0.28);
    }

    .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }

    .runner-key-box {
      background: rgba(168, 85, 247, 0.09); border: 1px solid rgba(168, 85, 247, 0.28);
      border-radius: 18px; padding: 14px 16px; margin-bottom: 16px;
    }

    .min-price-strip {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
      background: rgba(16, 185, 129, 0.09); border: 1px solid rgba(16, 185, 129, 0.28);
      border-radius: 14px; padding: 10px 14px; margin-top: 8px; font-size: 13px;
    }

    label {
      display: block; font-weight: 700; font-size: 11.5px; text-transform: uppercase;
      letter-spacing: 0.05em; margin-bottom: 6px; color: #cbd5e1;
    }

    input, select {
      width: 100%; padding: 9px 12px; border: 1px solid rgba(148, 163, 184, 0.24);
      border-radius: 12px; font-size: 13.5px; background: rgba(9, 13, 26, 0.85); color: #f8fafc;
      transition: border-color 0.18s ease, box-shadow 0.18s ease;
    }
    input::placeholder { color: #64748b; }
    input:focus, select:focus {
      outline: none; border-color: var(--vibe-1); box-shadow: 0 0 0 3px rgba(168, 85, 247, 0.25);
    }
    .inline-input { width: auto; }

    button {
      padding: 9px 16px; border: none; border-radius: 12px; font-weight: 700;
      cursor: pointer; font-size: 13.5px; transition: transform 0.16s cubic-bezier(0.22, 1, 0.36, 1), filter 0.15s ease;
    }
    button:active:not(:disabled) { transform: scale(0.95); }
    button:hover:not(:disabled) { transform: translateY(-1px); filter: brightness(1.08); }

    .btn-primary { background: var(--grad); color: #fff; box-shadow: 0 8px 22px -6px rgba(168, 85, 247, 0.55); }
    .btn-success { background: var(--grad-mint); color: #041316; box-shadow: 0 8px 22px -6px rgba(16, 185, 129, 0.45); }
    .btn-danger { background: var(--grad-fire); color: #fff; box-shadow: 0 8px 20px -6px rgba(244, 63, 94, 0.45); }
    .btn-secondary { background: rgba(255, 255, 255, 0.08); color: #f1f5f9; border: 1px solid rgba(255, 255, 255, 0.12); }
    .btn-sm { padding: 6px 11px; font-size: 12px; border-radius: 10px; }
    button:disabled { opacity: 0.45; cursor: not-allowed; transform: none; }

    .store-meta { font-size: 12.5px; color: #67e8f9; font-weight: 600; margin-top: 6px; word-break: break-all; }
    .store-meta a { color: #c084fc; }
    .rate-meta { font-size: 12px; color: #34d399; font-weight: 600; margin-top: 6px; }

    .autocomplete-wrap { position: relative; }
    .suggestions {
      position: absolute; z-index: 65; left: 0; right: 0; top: 100%; margin-top: 6px;
      background: #11182e; border: 1px solid var(--border-glow); border-radius: 14px;
      max-height: 250px; overflow-y: auto; box-shadow: 0 18px 36px rgba(0, 0, 0, 0.78); display: none;
    }
    .suggestion-item { padding: 9px 12px; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.06); font-size: 13.5px; }
    .suggestion-item:hover { background: rgba(168, 85, 247, 0.2); }
    .suggestion-url { font-size: 12px; color: var(--muted); }

    .scroll-box {
      max-height: 270px; overflow-y: auto; border: 1px solid var(--border);
      border-radius: 16px; padding: 8px 12px; background: rgba(8, 12, 24, 0.65);
    }
    .list-item {
      padding: 7px 4px; border-bottom: 1px solid rgba(255,255,255,0.06); font-size: 13.5px;
      display: flex; align-items: center; gap: 8px;
    }
    .list-item:last-child { border-bottom: none; }
    .list-item input[type="checkbox"] { width: auto; accent-color: var(--vibe-1); }

    .pill {
      background: rgba(168, 85, 247, 0.2); color: #e9d5ff;
      border: 1px solid rgba(168, 85, 247, 0.35);
      padding: 2px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
    }
    .pill-mint {
      background: rgba(16, 185, 129, 0.18); color: #6ee7b7;
      border: 1px solid rgba(16, 185, 129, 0.35);
      padding: 2px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700;
    }

    .toast-banner {
      display: none; position: fixed; right: 20px; bottom: 20px; z-index: 200;
      max-width: 420px; padding: 13px 18px; border-radius: 16px;
      font-size: 13.5px; font-weight: 700; backdrop-filter: blur(16px);
      box-shadow: 0 18px 40px rgba(0, 0, 0, 0.6); animation: popIn 0.22s ease;
    }
    .toast-info { background: rgba(30, 27, 75, 0.92); border: 1px solid rgba(168, 85, 247, 0.55); color: #f3e8ff; }
    .toast-warn { background: rgba(76, 5, 25, 0.94); border: 1px solid rgba(244, 63, 94, 0.65); color: #ffe4e6; }

    @keyframes popIn {
      from { opacity: 0; transform: translateY(12px) scale(0.96); }
      to { opacity: 1; transform: translateY(0) scale(1); }
    }

    table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13.5px; }
    th, td { border-bottom: 1px solid rgba(255,255,255,0.08); padding: 10px 10px; text-align: left; vertical-align: top; }
    th { background: rgba(255, 255, 255, 0.04); color: #cbd5e1; font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.05em; }
    tr:hover td { background: rgba(255, 255, 255, 0.02); }

    .badge-hb { background: rgba(245, 158, 11, 0.2); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.35); padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 700; }
    .badge-pb { background: rgba(6, 182, 212, 0.18); color: #67e8f9; border: 1px solid rgba(6, 182, 212, 0.35); padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 700; }

    pre {
      background: #050811; color: #a5f3fc; padding: 14px; border-radius: 16px;
      overflow-x: auto; font-size: 12.5px; max-height: 170px; border: 1px solid rgba(255,255,255,0.08);
    }

    .page-section { display: none; animation: pageSlide 0.25s cubic-bezier(0.22, 1, 0.36, 1); }
    .page-section.active { display: block; }

    @keyframes pageSlide {
      from { opacity: 0; transform: translateY(8px); }
      to { opacity: 1; transform: translateY(0); }
    }

    @media (max-width: 820px) {
      .stats-grid { grid-template-columns: repeat(2, 1fr); }
      .grid-2, .quick-grid { grid-template-columns: 1fr; }
      .topnav { border-radius: 20px; }
    }
  </style>
</head>
<body>
  <div class="aura-wrap">
    <div class="aura aura-1"></div>
    <div class="aura aura-2"></div>
    <div class="aura aura-3"></div>
  </div>

  <div class="app-shell">
    <nav class="topnav">
      <div class="brand">
        <span class="pulse-dot"></span>
        <span>ShelfVibe</span>
        <span class="vibe-tag">LKR Live</span>
      </div>
      <div class="nav-links">
        <button class="nav-btn active" data-page="home" onclick="navigateTo('home')">Home</button>
        <button class="nav-btn" data-page="by-store" onclick="navigateTo('by-store')">By Bookstore</button>
        <button class="nav-btn" data-page="by-book" onclick="navigateTo('by-book')">Compare Book</button>
        <button class="nav-btn" data-page="manage" onclick="navigateTo('manage')">Add & Mark Bought</button>
        <button class="nav-btn" data-page="results" onclick="navigateTo('results')">Results & Sync</button>
        <button class="nav-btn" data-page="keys" onclick="navigateTo('keys')">API Keys</button>
      </div>
      <button class="btn-secondary btn-sm" type="button" onclick="reloadSheetData()">Refresh Sheet</button>
    </nav>

    <div id="toastBanner" class="toast-banner"></div>

    <div class="container">
      <!-- HOME -->
      <section id="page-home" class="page-section active">
        <div class="card">
          <h1 class="page-title">Book & Price Playground</h1>
          <div class="sub">Hunt physical book prices in LKR, compare shops side-by-side, log new books or stores, and sync straight to Google Sheets.</div>

          <div class="stats-grid">
            <div class="stat-box">
              <div class="stat-num" id="statTotalBooks">-</div>
              <div class="stat-label">Total Books in Booklist</div>
            </div>
            <div class="stat-box">
              <div class="stat-num" id="statUnboughtBooks">-</div>
              <div class="stat-label">Unbought Queue</div>
            </div>
            <div class="stat-box">
              <div class="stat-num" id="statBoughtBooks">-</div>
              <div class="stat-label">Bought Books</div>
            </div>
            <div class="stat-box">
              <div class="stat-num" id="statSavedResults">-</div>
              <div class="stat-label">Results Ready to Sync</div>
            </div>
          </div>

          <div class="quick-grid">
            <div class="quick-card">
              <div>
                <strong style="font-size:15px;">1 Bookstore -> Multiple Books</strong>
                <div class="sub" style="margin:6px 0 0;">Pick one bookstore and sweep unbought books missing a price for that store.</div>
              </div>
              <div><button class="btn-primary btn-sm" onclick="navigateTo('by-store')">Launch By Bookstore -></button></div>
            </div>
            <div class="quick-card">
              <div>
                <strong style="font-size:15px;">1 Book -> Multiple Bookstores</strong>
                <div class="sub" style="margin:6px 0 0;">Compare one book across several bookstores with live currency conversion to LKR.</div>
              </div>
              <div><button class="btn-primary btn-sm" onclick="navigateTo('by-book')">Launch Compare Book -></button></div>
            </div>
            <div class="quick-card">
              <div>
                <strong style="font-size:15px;">Add Books, Bookstores & Mark Bought</strong>
                <div class="sub" style="margin:6px 0 0;">Add new rows to Booklist or Booksellers and log bought books into My Library.</div>
              </div>
              <div><button class="btn-secondary btn-sm" onclick="navigateTo('manage')">Open Manager -></button></div>
            </div>
            <div class="quick-card">
              <div>
                <strong style="font-size:15px;">API Keys Vault (Add, Edit & Delete)</strong>
                <div class="sub" style="margin:6px 0 0;">Manage your Gemini API keys on a dedicated page—update labels/keys or delete old ones.</div>
              </div>
              <div><button class="btn-secondary btn-sm" onclick="navigateTo('keys')">Manage API Keys -></button></div>
            </div>
          </div>
        </div>
      </section>

      <!-- BY BOOKSTORE -->
      <section id="page-by-store" class="page-section">
        <div class="card">
          <h2 class="page-title">Check Prices by Bookstore</h2>
          <div class="sub">Pick one store, pick unbought books missing a price there, and let the browser check them.</div>

          <div class="runner-key-box">
            <div class="row" style="margin-bottom:0;">
              <div style="min-width: 240px; flex: 1;">
                <label>Active Gemini API Key</label>
                <select id="storeApiKeySelect" class="key-sync-select" onchange="syncSelectedKeyIndex(this.value)"></select>
              </div>
              <div style="min-width: 230px; flex: 1;">
                <label>Gemini Model</label>
                <select id="storeModel" class="model-sync-select" onchange="syncSelectedModel(this.value)">
                  <option value="gemini-3.5-flash-lite" selected>gemini-3.5-flash-lite (Fastest)</option>
                  <option value="gemini-3.8-flash">gemini-3.8-flash (High accuracy)</option>
                </select>
              </div>
              <div style="padding-top: 18px;">
                <label style="font-weight:600; text-transform:none; letter-spacing:0; display:flex; align-items:center; gap:6px; cursor:pointer; color:#e2e8f0;">
                  <input id="storeAutoSwitch" class="autoswitch-sync" type="checkbox" checked style="width:auto;" onchange="syncAutoSwitch(this.checked)" />
                  Auto-switch key on 429 / 401 / 503
                </label>
              </div>
              <div style="padding-top: 18px;">
                <button class="btn-secondary btn-sm" type="button" onclick="navigateTo('keys')">Edit / Delete Keys</button>
              </div>
            </div>
          </div>

          <div class="grid-2">
            <div class="autocomplete-wrap">
              <label>Bookstore</label>
              <input id="storeSearch" type="text" placeholder="Type store name or click to browse..." autocomplete="off"
                     onfocus="showSuggestions()" oninput="filterStores()" />
              <div id="storeSuggestions" class="suggestions"></div>
              <div id="selectedStoreInfo" class="store-meta">Select a bookstore</div>
            </div>
            <div>
              <label>Live Rate to LKR (<span id="currencyCode">LKR</span> -> LKR)</label>
              <div style="display:flex; gap:6px;">
                <input id="rate" type="number" step="0.0001" value="1" />
                <button class="btn-secondary btn-sm" type="button" onclick="refreshStoreRate()">Live</button>
              </div>
              <div id="rateInfo" class="rate-meta"></div>
            </div>
          </div>

          <div style="margin-top: 16px;">
            <div class="row" style="justify-content: space-between; margin-bottom: 8px;">
              <div>
                <strong>Unbought Books Missing Price for <span id="activeStoreLabel" class="pill">-</span></strong>
                <span id="missingCount" style="font-size:13px; color:var(--muted); margin-left:6px;"></span>
              </div>
              <div class="row" style="margin-bottom:0; gap:6px;">
                <input id="bookFilter" class="inline-input" type="text" placeholder="Filter books..." style="width:160px; padding:6px 10px;" oninput="renderMissingBooks()" />
                <button class="btn-secondary btn-sm" type="button" onclick="selectTopN(3)">Select Next 3</button>
                <button class="btn-secondary btn-sm" type="button" onclick="selectTopN(5)">Select Next 5</button>
                <button class="btn-secondary btn-sm" type="button" onclick="clearStoreSelection()">Clear</button>
              </div>
            </div>
            <div id="booksContainer" class="scroll-box">Loading books...</div>
          </div>

          <div class="row" style="margin-top: 16px;">
            <button id="checkStoreBtn" class="btn-primary" type="button" onclick="checkByStore()">Check Selected Books</button>
            <button id="stopStoreBtn" class="btn-danger" type="button" onclick="stopRun()" disabled>Stop Run & Keep Found</button>
            <button class="btn-success" type="button" onclick="syncSheet()">Sync Results to Sheet</button>
            <span id="storeStatusText" style="font-size:13.5px; font-weight:700; color:#67e8f9;"></span>
          </div>
        </div>
      </section>

      <!-- COMPARE BOOK -->
      <section id="page-by-book" class="page-section">
        <div class="card">
          <h2 class="page-title">Compare One Book Across Multiple Bookstores</h2>
          <div class="sub">Search books by keyword or type a Row #—everything stays synced automatically and fetches paperback ISBNs when missing.</div>

          <div class="runner-key-box">
            <div class="row" style="margin-bottom:0;">
              <div style="min-width: 240px; flex: 1;">
                <label>Active Gemini API Key</label>
                <select id="bookApiKeySelect" class="key-sync-select" onchange="syncSelectedKeyIndex(this.value)"></select>
              </div>
              <div style="min-width: 230px; flex: 1;">
                <label>Gemini Model</label>
                <select id="bookModel" class="model-sync-select" onchange="syncSelectedModel(this.value)">
                  <option value="gemini-3.5-flash-lite" selected>gemini-3.5-flash-lite (Fastest)</option>
                  <option value="gemini-3.8-flash">gemini-3.8-flash (High accuracy)</option>
                </select>
              </div>
              <div style="padding-top: 18px;">
                <label style="font-weight:600; text-transform:none; letter-spacing:0; display:flex; align-items:center; gap:6px; cursor:pointer; color:#e2e8f0;">
                  <input id="bookAutoSwitch" class="autoswitch-sync" type="checkbox" checked style="width:auto;" onchange="syncAutoSwitch(this.checked)" />
                  Auto-switch key on 429 / 401 / 503
                </label>
              </div>
              <div style="padding-top: 18px;">
                <button class="btn-secondary btn-sm" type="button" onclick="navigateTo('keys')">Edit / Delete Keys</button>
              </div>
            </div>
          </div>

          <div class="grid-2" style="margin-bottom: 14px;">
            <div class="autocomplete-wrap">
              <label>Search & Select Book (Title, Author or Keyword)</label>
              <input id="compareBookSearch" type="text" placeholder="Type title or keyword for suggestions..." autocomplete="off"
                     onfocus="showBookSuggestions()" oninput="filterBookSuggestions()" />
              <div id="compareBookSuggestions" class="suggestions"></div>
              <div class="min-price-strip" id="minPriceInfoBox">
                <span><strong>Min Price Store:</strong> <span id="minPriceStoreLabel" class="pill-mint">No prices yet</span></span>
                <span id="isbnLookupStatus" style="font-size:12px; color:var(--muted);"></span>
              </div>
            </div>

            <div>
              <label>Row #, Book Title & Paperback ISBN (Synced Both Ways)</label>
              <div style="display:flex; gap:8px; margin-bottom:8px;">
                <input id="compareCustomRow" class="inline-input" type="number" placeholder="Row #" style="width:95px;"
                       oninput="onRowNumberTyped()" />
                <input id="compareCustomTitle" type="text" placeholder="Book Title" oninput="onCustomTitleTyped()" />
              </div>
              <div style="display:flex; gap:8px; align-items:center;">
                <input id="compareCustomIsbn" type="text" placeholder="Paperback ISBN (auto-fetched if blank)" />
                <button class="btn-secondary btn-sm" type="button" onclick="fetchIsbnForCurrentBook(true)" style="white-space:nowrap;">Find ISBN</button>
              </div>
            </div>
          </div>

          <div class="row" style="justify-content: space-between; margin-bottom: 8px;">
            <div>
              <strong>Select Bookstores to Check</strong>
              <span id="compareStoreCount" style="font-size:13px; color:var(--muted); margin-left:6px;"></span>
            </div>
            <div class="row" style="margin-bottom:0; gap:6px;">
              <input id="compareStoreFilter" class="inline-input" type="text" placeholder="Filter stores..." style="width:160px; padding:6px 10px;" oninput="renderCompareStores()" />
              <button class="btn-secondary btn-sm" type="button" onclick="selectMissingStoresForBook()">Select Stores Missing Price</button>
              <button class="btn-secondary btn-sm" type="button" onclick="clearCompareStores()">Clear</button>
            </div>
          </div>
          <div id="compareStoresContainer" class="scroll-box">Loading bookstores...</div>

          <div class="row" style="margin-top: 16px;">
            <button id="checkBookMultiBtn" class="btn-primary" type="button" onclick="checkOneBookAcrossStores()">Compare Across Selected Stores</button>
            <button id="stopBookMultiBtn" class="btn-danger" type="button" onclick="stopRun()" disabled>Stop Run & Keep Found</button>
            <button class="btn-success" type="button" onclick="syncSheet()">Sync Results to Sheet</button>
            <span id="compareStatusText" style="font-size:13.5px; font-weight:700; color:#67e8f9;"></span>
          </div>
        </div>
      </section>

      <!-- ADD & MARK BOUGHT -->
      <section id="page-manage" class="page-section">
        <div class="grid-2">
          <div class="card">
            <h3 style="margin-top:0; font-weight:800;">Add New Book to Booklist</h3>
            <label>Book Title *</label>
            <input id="newBookTitle" type="text" placeholder="e.g. Project Hail Mary" style="margin-bottom:10px;" />
            <label>Author</label>
            <input id="newBookAuthor" type="text" placeholder="e.g. Andy Weir" style="margin-bottom:10px;" />
            <label>ISBN</label>
            <input id="newBookIsbn" type="text" placeholder="e.g. 978-0593135204" style="margin-bottom:10px;" />
            <label>Publisher</label>
            <input id="newBookPublisher" type="text" placeholder="e.g. Ballantine Books" style="margin-bottom:14px;" />
            <button class="btn-primary" type="button" onclick="submitNewBook()">Save Book to Google Sheet</button>
          </div>

          <div class="card">
            <h3 style="margin-top:0; font-weight:800;">Add New Bookstore</h3>
            <label>Bookstore Name *</label>
            <input id="newStoreName" type="text" placeholder="e.g. Makeen Books" style="margin-bottom:10px;" />
            <label>Website URL</label>
            <input id="newStoreWebsite" type="text" placeholder="e.g. https://www.makeenbooks.com" style="margin-bottom:10px;" />
            <label>Country</label>
            <input id="newStoreCountry" type="text" value="Sri Lanka" style="margin-bottom:10px;" />
            <div class="grid-2" style="gap:10px; margin-bottom:14px;">
              <div>
                <label>WhatsApp / Phone</label>
                <input id="newStoreWhatsapp" type="text" placeholder="Optional" />
              </div>
              <div>
                <label>Email</label>
                <input id="newStoreEmail" type="text" placeholder="Optional" />
              </div>
            </div>
            <button class="btn-primary" type="button" onclick="submitNewStore()">Add Store to Google Sheet</button>
          </div>
        </div>

        <div class="card">
          <h3 style="margin-top:0; font-weight:800;">Mark Book as Bought</h3>
          <div class="sub">Updates <code>Bought = TRUE</code> and <code>Purchased From</code> on <code>Booklist</code>, and logs the book into <code>My Library</code>.</div>
          <div class="row">
            <div style="min-width: 280px; flex: 1;">
              <label>Select Unbought Book</label>
              <select id="boughtBookSelect"></select>
            </div>
            <div style="min-width: 220px;">
              <label>Purchased From (Store)</label>
              <select id="boughtStoreSelect"></select>
            </div>
            <div style="width: 150px;">
              <label>Bought Price (LKR)</label>
              <input id="boughtPriceInput" type="number" step="0.01" placeholder="e.g. 2490" />
            </div>
            <div style="padding-top: 20px;">
              <button class="btn-success" type="button" onclick="submitMarkBought()">Mark as Bought</button>
            </div>
          </div>
        </div>
      </section>

      <!-- RESULTS & SYNC -->
      <section id="page-results" class="page-section">
        <div class="card">
          <div class="row" style="justify-content: space-between; margin-bottom: 6px;">
            <div>
              <h2 class="page-title" style="margin-bottom:2px;">Saved Results & Google Sheet Sync</h2>
              <div class="sub" style="margin-bottom:0;">Stored locally in <code>results.json</code> until synced or cleared.</div>
            </div>
            <div class="row" style="margin-bottom:0;">
              <button class="btn-success" type="button" onclick="syncSheet()">Sync Results to Google Sheet</button>
              <button class="btn-secondary" type="button" onclick="clearResults()">Clear Saved Results</button>
            </div>
          </div>
          <table>
            <thead>
              <tr>
                <th>Row</th>
                <th>Book Title</th>
                <th>Bookstore / Website</th>
                <th>Format</th>
                <th>Raw Price</th>
                <th>LKR Price</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody id="resultsBody"></tbody>
          </table>
        </div>
      </section>

      <!-- API KEYS PAGE -->
      <section id="page-keys" class="page-section">
        <div class="grid-2">
          <div class="card">
            <h2 class="page-title" id="keyFormTitle">Add New API Key</h2>
            <div class="sub" id="keyFormSub">Save a new Gemini API key for automatic rotation on quota / overload errors.</div>
            <input id="editKeyIndex" type="hidden" value="-1" />
            <label>Account Label</label>
            <input id="keyLabelInput" type="text" placeholder="e.g. Account 2 (Backup)" style="margin-bottom:10px;" />
            <label id="keySecretLabel">API Key *</label>
            <input id="keySecretInput" type="password" placeholder="Paste AIzaSy... or AQ... API key" style="margin-bottom:14px;" />
            <div class="row" style="margin-bottom:0;">
              <button id="saveKeyBtn" class="btn-primary" type="button" onclick="saveOrUpdateKey()">+ Save API Key</button>
              <button id="cancelEditKeyBtn" class="btn-secondary" type="button" onclick="resetKeyForm()" style="display:none;">Cancel Edit</button>
            </div>
          </div>

          <div class="card">
            <h3 style="margin-top:0; font-weight:800;">Saved API Keys</h3>
            <div class="sub">Update any key's label or secret, or delete keys you no longer use.</div>
            <div id="keysManagerList">Loading keys...</div>
          </div>
        </div>
      </section>

      <div class="card">
        <h3 style="margin-top:0; font-weight:800;">Activity Log</h3>
        <pre id="logBox">Ready.</pre>
      </div>
    </div>
  </div>

<script>
  let apiKeys = [];
  let stores = [];
  let allBooks = [];
  let currentResults = [];
  let selectedKeyIndex = 0;
  let selectedStore = { name: "amazon.in", website: "https://www.amazon.in", currency: "INR" };
  let activeCompareBook = null;
  let selectedRows = new Set();
  let compareSelectedStores = new Set();
  let toastTimer = null;
  let isbnCache = {};

  function navigateTo(pageName) {
    document.querySelectorAll(".page-section").forEach(el => el.classList.remove("active"));
    document.querySelectorAll(".nav-btn").forEach(el => el.classList.remove("active"));
    const target = document.getElementById("page-" + pageName);
    if (target) target.classList.add("active");
    const btn = document.querySelector(`.nav-btn[data-page="${pageName}"]`);
    if (btn) btn.classList.add("active");
  }

  function logMsg(msg) {
    const box = document.getElementById("logBox");
    box.textContent += "\\n" + msg;
    box.scrollTop = box.scrollHeight;
  }

  function showBanner(text, isWarn = false) {
    const b = document.getElementById("toastBanner");
    b.className = "toast-banner " + (isWarn ? "toast-warn" : "toast-info");
    b.textContent = text;
    b.style.display = "block";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { b.style.display = "none"; }, 4800);
  }

  function updateStats() {
    const total = allBooks.length;
    const bought = allBooks.filter(b => b.bought).length;
    const unbought = total - bought;
    document.getElementById("statTotalBooks").textContent = total;
    document.getElementById("statUnboughtBooks").textContent = unbought;
    document.getElementById("statBoughtBooks").textContent = bought;
    document.getElementById("statSavedResults").textContent = currentResults.length;
  }

  function syncSelectedKeyIndex(val) {
    const idx = parseInt(val, 10);
    if (!isNaN(idx) && idx >= 0) selectedKeyIndex = idx;
    document.querySelectorAll(".key-sync-select").forEach(sel => {
      if (apiKeys.length) sel.value = String(Math.min(selectedKeyIndex, apiKeys.length - 1));
    });
  }

  function syncSelectedModel(val) {
    document.querySelectorAll(".model-sync-select").forEach(sel => { sel.value = val; });
  }

  function syncAutoSwitch(checked) {
    document.querySelectorAll(".autoswitch-sync").forEach(cb => { cb.checked = checked; });
  }

  function getActiveModel() {
    const el = document.getElementById("storeModel") || document.getElementById("bookModel");
    return el ? el.value : "gemini-3.5-flash-lite";
  }

  function getAutoSwitch() {
    const el = document.getElementById("storeAutoSwitch") || document.getElementById("bookAutoSwitch");
    return el ? el.checked : true;
  }

  function renderApiKeys() {
    const selects = document.querySelectorAll(".key-sync-select");
    if (!apiKeys.length) {
      selects.forEach(sel => { sel.innerHTML = `<option value="-1">No API key saved — open API Keys tab</option>`; });
    } else {
      if (selectedKeyIndex >= apiKeys.length) selectedKeyIndex = 0;
      const html = apiKeys.map((k, idx) => `<option value="${idx}">${k.label} (${k.masked})</option>`).join("");
      selects.forEach(sel => { sel.innerHTML = html; sel.value = String(selectedKeyIndex); });
    }
    renderKeysManager();
  }

  function renderKeysManager() {
    const box = document.getElementById("keysManagerList");
    if (!apiKeys.length) {
      box.innerHTML = `<div class="sub" style="margin-bottom:0;">No API keys saved yet. Add one on the left.</div>`;
      return;
    }
    box.innerHTML = apiKeys.map((k, idx) => `
      <div class="list-item" style="justify-content:space-between; gap:10px; padding:10px 6px;">
        <div>
          <strong>${k.label}</strong>
          <span class="pill" style="margin-left:6px;">${k.masked}</span>
          ${idx === selectedKeyIndex ? '<span class="badge-pb" style="margin-left:6px;">Active</span>' : ''}
        </div>
        <div class="row" style="margin-bottom:0; gap:6px;">
          <button class="btn-secondary btn-sm" type="button" onclick="startEditKey(${idx})">Update</button>
          <button class="btn-danger btn-sm" type="button" onclick="deleteApiKey(${idx})">Delete</button>
        </div>
      </div>
    `).join("");
  }

  function startEditKey(idx) {
    const item = apiKeys[idx];
    if (!item) return;
    document.getElementById("editKeyIndex").value = String(idx);
    document.getElementById("keyFormTitle").textContent = `Update API Key #${idx + 1}`;
    document.getElementById("keyFormSub").textContent = "Change the label, paste a replacement key, or leave key blank to keep existing.";
    document.getElementById("keyLabelInput").value = item.label;
    document.getElementById("keySecretLabel").textContent = "New API Key (leave blank to keep current)";
    document.getElementById("keySecretInput").value = "";
    document.getElementById("saveKeyBtn").textContent = "Update API Key";
    document.getElementById("cancelEditKeyBtn").style.display = "inline-block";
  }

  function resetKeyForm() {
    document.getElementById("editKeyIndex").value = "-1";
    document.getElementById("keyFormTitle").textContent = "Add New API Key";
    document.getElementById("keyFormSub").textContent = "Save a new Gemini API key for automatic rotation on quota / overload errors.";
    document.getElementById("keyLabelInput").value = "";
    document.getElementById("keySecretLabel").textContent = "API Key *";
    document.getElementById("keySecretInput").value = "";
    document.getElementById("saveKeyBtn").textContent = "+ Save API Key";
    document.getElementById("cancelEditKeyBtn").style.display = "none";
  }

  async function saveOrUpdateKey() {
    const editIdx = parseInt(document.getElementById("editKeyIndex").value, 10);
    const label = document.getElementById("keyLabelInput").value.trim() || `Account ${apiKeys.length + 1}`;
    const key = document.getElementById("keySecretInput").value.trim();

    if (editIdx >= 0) {
      const resp = await fetch(`/api/keys/${editIdx}`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label, key })
      });
      const data = await resp.json();
      if (data.ok) {
        apiKeys = data.keys; renderApiKeys(); resetKeyForm();
        showBanner(`Updated API key "${label}".`); logMsg(`Updated API key #${editIdx + 1} (${label}).`);
      } else showBanner("Could not update key: " + data.error, true);
      return;
    }

    if (!key) { showBanner("Paste your Gemini API key first.", true); return; }
    const resp = await fetch("/api/keys", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label, key })
    });
    const data = await resp.json();
    if (data.ok) {
      apiKeys = data.keys; selectedKeyIndex = apiKeys.length - 1;
      renderApiKeys(); resetKeyForm();
      showBanner(`Saved API key "${label}".`); logMsg(`Saved API key: ${label}`);
    } else showBanner("Could not save key: " + data.error, true);
  }

  async function deleteApiKey(idx) {
    const target = apiKeys[idx];
    const resp = await fetch(`/api/keys/${idx}`, { method: "DELETE" });
    const data = await resp.json();
    if (data.ok) {
      apiKeys = data.keys;
      if (selectedKeyIndex >= apiKeys.length) selectedKeyIndex = Math.max(0, apiKeys.length - 1);
      renderApiKeys(); resetKeyForm();
      showBanner(`Deleted key "${target ? target.label : '#' + (idx + 1)}".`);
      logMsg(`Deleted API key at index ${idx}.`);
    } else showBanner("Could not delete key: " + data.error, true);
  }

  function showSuggestions() {
    filterStores();
    document.getElementById("storeSuggestions").style.display = "block";
  }

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".autocomplete-wrap")) {
      const s1 = document.getElementById("storeSuggestions");
      const s2 = document.getElementById("compareBookSuggestions");
      if (s1) s1.style.display = "none";
      if (s2) s2.style.display = "none";
    }
  });

  function filterStores() {
    const q = document.getElementById("storeSearch").value.trim().toLowerCase();
    const box = document.getElementById("storeSuggestions");
    const matches = stores.filter(s =>
      s.name.toLowerCase().includes(q) || (s.website && s.website.toLowerCase().includes(q))
    );
    box.innerHTML = matches.length
      ? matches.map(s => `
          <div class="suggestion-item" onclick='chooseStore(${JSON.stringify(s).replace(/'/g, "&#39;")})'>
            <strong>${s.name}</strong> <span class="pill">${s.currency}</span>
            <div class="suggestion-url">${s.website || "No website URL listed"}</div>
          </div>
        `).join("")
      : `<div class="suggestion-item">No matching bookstore found.</div>`;
    box.style.display = "block";
  }

  async function chooseStore(storeObj) {
    selectedStore = storeObj;
    document.getElementById("storeSearch").value = storeObj.name;
    document.getElementById("storeSuggestions").style.display = "none";
    document.getElementById("selectedStoreInfo").innerHTML = storeObj.website
      ? `Selected: <strong>${storeObj.name}</strong> — <a href="${storeObj.website}" target="_blank">${storeObj.website}</a>`
      : `Selected: <strong>${storeObj.name}</strong> (No website URL)`;
    document.getElementById("activeStoreLabel").textContent = storeObj.name;
    document.getElementById("currencyCode").textContent = storeObj.currency;
    selectedRows.clear();
    renderMissingBooks();
    await refreshStoreRate();
  }

  async function refreshStoreRate() {
    const cur = selectedStore.currency || "LKR";
    try {
      const resp = await fetch(`/api/rate?currency=${encodeURIComponent(cur)}`);
      const data = await resp.json();
      document.getElementById("rate").value = data.rate;
      document.getElementById("rateInfo").textContent = `${data.source}: 1 ${cur} = ${data.rate} LKR`;
    } catch (e) {
      document.getElementById("rateInfo").textContent = "Could not fetch live rate.";
    }
  }

  function getMissingBooksForStore() {
    const col = selectedStore.name;
    const filterText = (document.getElementById("bookFilter").value || "").trim().toLowerCase();
    return allBooks.filter(b => {
      if (b.bought) return false;
      const existingPrice = b.prices ? b.prices[col] : "";
      if (existingPrice !== "" && existingPrice !== null && String(existingPrice).trim() !== "") return false;
      if (filterText) {
        const hay = `${b.row} ${b.title} ${b.author} ${b.isbn}`.toLowerCase();
        if (!hay.includes(filterText)) return false;
      }
      return true;
    });
  }

  function renderMissingBooks() {
    const container = document.getElementById("booksContainer");
    const missing = getMissingBooksForStore();
    document.getElementById("missingCount").textContent = `(${missing.length} unbought books need a price)`;

    if (!allBooks.length) {
      container.innerHTML = "<em>Click Refresh Sheet to load books.</em>";
      return;
    }
    if (!missing.length) {
      container.innerHTML = `<em>All unbought books already have a price under <strong>${selectedStore.name}</strong>.</em>`;
      return;
    }
    container.innerHTML = missing.map(b => `
      <div class="list-item">
        <input type="checkbox" ${selectedRows.has(b.row) ? "checked" : ""} onchange="toggleRow(${b.row}, this.checked)" />
        <span><strong>Row ${b.row}:</strong> ${b.title} ${b.author ? "<span style='color:var(--muted)'>by " + b.author + "</span>" : ""}</span>
      </div>
    `).join("");
  }

  function toggleRow(rowNum, checked) {
    if (checked) selectedRows.add(rowNum);
    else selectedRows.delete(rowNum);
  }

  function selectTopN(n) {
    selectedRows.clear();
    getMissingBooksForStore().slice(0, n).forEach(b => selectedRows.add(b.row));
    renderMissingBooks();
  }

  function clearStoreSelection() {
    selectedRows.clear();
    renderMissingBooks();
  }

  function computeMinPriceStore(book) {
    if (!book) return null;
    let best = null;
    if (book.prices && typeof book.prices === "object") {
      for (const [stName, val] of Object.entries(book.prices)) {
        if (val === "" || val === null || val === undefined) continue;
        const num = parseFloat(String(val).replace(/[^0-9.]/g, ""));
        if (!isNaN(num) && num > 0) {
          if (!best || num < best.price) best = { store: stName, price: num, source: "Sheet" };
        }
      }
    }
    for (const r of currentResults) {
      if (parseInt(r.row, 10) === parseInt(book.row, 10) && r.lkr_price !== null && r.lkr_price !== undefined) {
        const num = parseFloat(r.lkr_price);
        if (!isNaN(num) && num > 0) {
          if (!best || num < best.price) best = { store: r.store || "Saved Result", price: num, source: "Results" };
        }
      }
    }
    return best;
  }

  function updateMinPriceDisplay(book) {
    const labelEl = document.getElementById("minPriceStoreLabel");
    const minInfo = computeMinPriceStore(book);
    if (!minInfo) {
      labelEl.textContent = "No prices yet";
      return;
    }
    labelEl.textContent = `${minInfo.store} — LKR ${minInfo.price.toLocaleString()}`;
  }

  function showBookSuggestions() {
    filterBookSuggestions();
    document.getElementById("compareBookSuggestions").style.display = "block";
  }

  function filterBookSuggestions() {
    const q = (document.getElementById("compareBookSearch").value || "").trim().toLowerCase();
    const box = document.getElementById("compareBookSuggestions");
    const pool = allBooks.filter(b => !b.bought);
    const matches = q
      ? pool.filter(b =>
          String(b.row).includes(q) ||
          (b.title || "").toLowerCase().includes(q) ||
          (b.author || "").toLowerCase().includes(q) ||
          (b.isbn || "").toLowerCase().includes(q)
        )
      : pool;

    box.innerHTML = matches.length
      ? matches.slice(0, 30).map(b => {
          const minInfo = computeMinPriceStore(b);
          const minBadge = minInfo ? `Min: ${minInfo.price} LKR (${minInfo.store})` : "No price yet";
          return `
            <div class="suggestion-item" onclick="selectBookByRow(${b.row})">
              <strong>Row ${b.row}: ${b.title}</strong>
              <span class="pill" style="margin-left:6px;">${minBadge}</span>
              <div class="suggestion-url">${b.author || "Unknown author"}${b.isbn ? " · ISBN: " + b.isbn : ""}</div>
            </div>
          `;
        }).join("")
      : `<div class="suggestion-item">No matching unbought book found.</div>`;
    box.style.display = "block";
  }

  async function selectBookByRow(rowNum, fromRowTyping = false) {
    const targetRow = parseInt(rowNum, 10);
    const found = allBooks.find(b => parseInt(b.row, 10) === targetRow);
    document.getElementById("compareBookSuggestions").style.display = "none";

    if (found) {
      activeCompareBook = found;
      if (!fromRowTyping) {
        document.getElementById("compareCustomRow").value = String(found.row);
      }
      document.getElementById("compareBookSearch").value = found.title;
      document.getElementById("compareCustomTitle").value = found.title;
      document.getElementById("compareCustomIsbn").value = found.isbn || "";
      updateMinPriceDisplay(found);
      renderCompareStores();

      if (!found.isbn || !String(found.isbn).trim()) {
        await fetchIsbnForCurrentBook(false);
      } else {
        document.getElementById("isbnLookupStatus").textContent = "ISBN from Booklist";
      }
    } else if (!isNaN(targetRow) && targetRow > 0) {
      activeCompareBook = { row: targetRow, title: "", isbn: "", author: "", prices: {} };
      document.getElementById("compareBookSearch").value = "";
      document.getElementById("compareCustomTitle").value = "";
      document.getElementById("compareCustomIsbn").value = "";
      document.getElementById("minPriceStoreLabel").textContent = `Row ${targetRow} (not in sheet)`;
      renderCompareStores();
    }
  }

  function onRowNumberTyped() {
    const raw = document.getElementById("compareCustomRow").value.trim();
    if (!raw) return;
    const rowNum = parseInt(raw, 10);
    if (!isNaN(rowNum) && rowNum > 0) {
      selectBookByRow(rowNum, true);
    }
  }

  function onCustomTitleTyped() {
    const t = document.getElementById("compareCustomTitle").value;
    document.getElementById("compareBookSearch").value = t;
    if (activeCompareBook) {
      activeCompareBook = { ...activeCompareBook, title: t };
    }
    renderCompareStores();
  }

  async function fetchIsbnForCurrentBook(showToastIfMissing = false) {
    const title = document.getElementById("compareCustomTitle").value.trim();
    const author = activeCompareBook && activeCompareBook.author ? activeCompareBook.author : "";
    if (!title) return;

    const cacheKey = `${title.toLowerCase()}::${author.toLowerCase()}`;
    if (isbnCache[cacheKey]) {
      document.getElementById("compareCustomIsbn").value = isbnCache[cacheKey];
      document.getElementById("isbnLookupStatus").textContent = "Paperback ISBN (cached)";
      return;
    }

    document.getElementById("isbnLookupStatus").textContent = "Searching paperback ISBN online...";
    try {
      const resp = await fetch(`/api/isbn-lookup?title=${encodeURIComponent(title)}&author=${encodeURIComponent(author)}`);
      const data = await resp.json();
      if (data.ok && data.isbn) {
        isbnCache[cacheKey] = data.isbn;
        document.getElementById("compareCustomIsbn").value = data.isbn;
        document.getElementById("isbnLookupStatus").textContent = `ISBN via ${data.source}`;
      } else {
        document.getElementById("isbnLookupStatus").textContent = "ISBN not found online";
        if (showToastIfMissing) showBanner(`Could not find paperback ISBN online for "${title}".`, true);
      }
    } catch (e) {
      document.getElementById("isbnLookupStatus").textContent = "ISBN lookup offline";
    }
  }

  function populateCompareAndManageSelectors() {
    const unboughtBooks = allBooks.filter(b => !b.bought);

    const boughtBookSel = document.getElementById("boughtBookSelect");
    boughtBookSel.innerHTML = unboughtBooks.map(b =>
      `<option value="${b.row}">Row ${b.row}: ${b.title}</option>`
    ).join("");

    const boughtStoreSel = document.getElementById("boughtStoreSelect");
    boughtStoreSel.innerHTML = `<option value="">-- Select Store --</option>` + stores.map(s =>
      `<option value="${s.name}">${s.name}</option>`
    ).join("");

    if (unboughtBooks.length) {
      const currentRow = activeCompareBook ? parseInt(activeCompareBook.row, 10) : unboughtBooks[0].row;
      const match = unboughtBooks.find(b => parseInt(b.row, 10) === currentRow) || unboughtBooks[0];
      selectBookByRow(match.row, false);
    } else {
      renderCompareStores();
    }
  }

  function getSelectedCompareBook() {
    const cTitle = document.getElementById("compareCustomTitle").value.trim();
    const cRow = parseInt(document.getElementById("compareCustomRow").value, 10) || (activeCompareBook ? activeCompareBook.row : 999);
    const cIsbn = document.getElementById("compareCustomIsbn").value.trim();
    const basePrices = activeCompareBook && activeCompareBook.prices ? activeCompareBook.prices : {};
    const baseAuthor = activeCompareBook && activeCompareBook.author ? activeCompareBook.author : "";
    return { row: cRow, title: cTitle, isbn: cIsbn, author: baseAuthor, prices: basePrices };
  }

  function renderCompareStores() {
    const box = document.getElementById("compareStoresContainer");
    const filterText = (document.getElementById("compareStoreFilter").value || "").trim().toLowerCase();
    const book = getSelectedCompareBook();

    const filtered = stores.filter(s => {
      if (!s.website) return false;
      if (filterText) {
        return s.name.toLowerCase().includes(filterText) || s.website.toLowerCase().includes(filterText);
      }
      return true;
    });

    document.getElementById("compareStoreCount").textContent = `(${compareSelectedStores.size} selected)`;

    if (!filtered.length) {
      box.innerHTML = "<em>No bookstores with website URLs match your filter.</em>";
      return;
    }

    box.innerHTML = filtered.map(s => {
      const existingPrice = book && book.prices ? book.prices[s.name] : "";
      const hasPrice = existingPrice !== "" && existingPrice !== null && existingPrice !== undefined;
      return `
        <div class="list-item">
          <input type="checkbox" ${compareSelectedStores.has(s.name) ? "checked" : ""} onchange="toggleCompareStore('${s.name.replace(/'/g, "&#39;")}', this.checked)" />
          <span><strong>${s.name}</strong> <span class="pill">${s.currency}</span> <span style="color:var(--muted); font-size:12px;">${s.website}</span></span>
          <span style="margin-left:auto; font-size:12px; color:${hasPrice ? '#34d399' : 'var(--muted)'};">${hasPrice ? 'Sheet: ' + existingPrice + ' LKR' : 'No price yet'}</span>
        </div>
      `;
    }).join("");
  }

  function toggleCompareStore(storeName, checked) {
    if (checked) compareSelectedStores.add(storeName);
    else compareSelectedStores.delete(storeName);
    document.getElementById("compareStoreCount").textContent = `(${compareSelectedStores.size} selected)`;
  }

  function selectMissingStoresForBook() {
    const book = getSelectedCompareBook();
    compareSelectedStores.clear();
    stores.forEach(s => {
      if (!s.website) return;
      const existingPrice = book && book.prices ? book.prices[s.name] : "";
      if (existingPrice === "" || existingPrice === null || existingPrice === undefined) {
        compareSelectedStores.add(s.name);
      }
    });
    renderCompareStores();
  }

  function clearCompareStores() {
    compareSelectedStores.clear();
    renderCompareStores();
  }

  async function stopRun() {
    document.getElementById("stopStoreBtn").disabled = true;
    document.getElementById("stopBookMultiBtn").disabled = true;
    await fetch("/api/stop", { method: "POST" });
    logMsg("Stop requested — halting cleanly and saving found results...");
  }

  async function checkByStore() {
    if (!apiKeys.length || selectedKeyIndex < 0) {
      showBanner("Add a Gemini API key in the API Keys tab first.", true);
      return;
    }
    const booksToRun = allBooks.filter(b => selectedRows.has(b.row));
    if (!booksToRun.length) {
      showBanner("Select at least one book first.", true);
      return;
    }
    if (!selectedStore.website) {
      showBanner(`"${selectedStore.name}" has no website URL.`, true);
      return;
    }

    const rate = parseFloat(document.getElementById("rate").value) || 1.0;
    const modelName = getActiveModel();
    const autoSwitch = getAutoSwitch();

    document.getElementById("checkStoreBtn").disabled = true;
    document.getElementById("stopStoreBtn").disabled = false;
    document.getElementById("storeStatusText").textContent = `Checking ${booksToRun.length} book(s) on ${selectedStore.name}...`;
    logMsg(`Mode [By Bookstore]: Checking ${booksToRun.length} book(s) on ${selectedStore.name}...`);

    try {
      const resp = await fetch("/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          books: booksToRun,
          watchlist: getMissingBooksForStore(),
          store_name: selectedStore.name,
          store_url: selectedStore.website,
          currency: selectedStore.currency,
          rate,
          model: modelName,
          key_index: selectedKeyIndex,
          auto_switch_key: autoSwitch
        })
      });
      const data = await resp.json();
      if (data.results) {
        currentResults = data.results;
        renderResults();
        updateStats();
      }
      if (data.active_key_index !== undefined) {
        syncSelectedKeyIndex(data.active_key_index);
      }
      selectedRows.clear();
      renderMissingBooks();
      showBanner(data.ok ? `Run finished. Saved results: ${currentResults.length}.` : `Stopped early: ${data.error}`, !data.ok);
      logMsg(`Finished store check. Total results: ${currentResults.length}.`);
    } catch (e) {
      showBanner("Error: " + e, true);
      logMsg("Error: " + e);
    } finally {
      document.getElementById("checkStoreBtn").disabled = false;
      document.getElementById("stopStoreBtn").disabled = true;
      document.getElementById("storeStatusText").textContent = "";
    }
  }

  async function checkOneBookAcrossStores() {
    if (!apiKeys.length || selectedKeyIndex < 0) {
      showBanner("Add a Gemini API key in the API Keys tab first.", true);
      return;
    }
    const book = getSelectedCompareBook();
    if (!book || !book.title) {
      showBanner("Select or enter a book first.", true);
      return;
    }
    if (!book.isbn) {
      await fetchIsbnForCurrentBook(false);
      book.isbn = document.getElementById("compareCustomIsbn").value.trim();
    }
    const chosenStores = stores.filter(s => compareSelectedStores.has(s.name) && s.website);
    if (!chosenStores.length) {
      showBanner("Select at least one bookstore with a website URL.", true);
      return;
    }

    const modelName = getActiveModel();
    const autoSwitch = getAutoSwitch();

    document.getElementById("checkBookMultiBtn").disabled = true;
    document.getElementById("stopBookMultiBtn").disabled = false;
    logMsg(`Mode [Compare Book]: Checking "${book.title}" across ${chosenStores.length} store(s)...`);

    try {
      for (let i = 0; i < chosenStores.length; i++) {
        const st = chosenStores[i];
        document.getElementById("compareStatusText").textContent = `Checking ${st.name} (${i + 1}/${chosenStores.length})...`;
        const rateResp = await fetch(`/api/rate?currency=${encodeURIComponent(st.currency || "LKR")}`);
        const rateData = await rateResp.json();
        const stRate = parseFloat(rateData.rate) || 1.0;

        const resp = await fetch("/api/check", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            books: [book],
            watchlist: [],
            store_name: st.name,
            store_url: st.website,
            currency: st.currency,
            rate: stRate,
            model: modelName,
            key_index: selectedKeyIndex,
            auto_switch_key: autoSwitch
          })
        });
        const data = await resp.json();
        if (data.results) {
          currentResults = data.results;
          renderResults();
          updateStats();
          updateMinPriceDisplay(book);
        }
        if (data.active_key_index !== undefined) {
          syncSelectedKeyIndex(data.active_key_index);
        }
        if (data.stopped_by_user || !data.ok) {
          showBanner(data.error || "Comparison stopped early.", true);
          break;
        }
      }
      showBanner(`Comparison complete for "${book.title}". View results in Results & Sync.`, false);
    } catch (e) {
      showBanner("Comparison error: " + e, true);
      logMsg("Comparison error: " + e);
    } finally {
      document.getElementById("checkBookMultiBtn").disabled = false;
      document.getElementById("stopBookMultiBtn").disabled = true;
      document.getElementById("compareStatusText").textContent = "";
    }
  }

  async function submitNewBook() {
    const title = document.getElementById("newBookTitle").value.trim();
    if (!title) { showBanner("Book title is required.", true); return; }
    const resp = await fetch("/api/books/add", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title,
        author: document.getElementById("newBookAuthor").value.trim(),
        isbn: document.getElementById("newBookIsbn").value.trim(),
        publisher: document.getElementById("newBookPublisher").value.trim()
      })
    });
    const data = await resp.json();
    if (data.ok) {
      document.getElementById("newBookTitle").value = "";
      document.getElementById("newBookAuthor").value = "";
      document.getElementById("newBookIsbn").value = "";
      document.getElementById("newBookPublisher").value = "";
      showBanner(`Added "${title}" to Booklist (Row ${data.row || "new"}).`);
      logMsg(`Added book "${title}" to Google Sheet.`);
      await reloadSheetData();
    } else showBanner("Could not add book: " + data.error, true);
  }

  async function submitNewStore() {
    const name = document.getElementById("newStoreName").value.trim();
    if (!name) { showBanner("Bookstore name is required.", true); return; }
    const resp = await fetch("/api/stores/add", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        website: document.getElementById("newStoreWebsite").value.trim(),
        country: document.getElementById("newStoreCountry").value.trim() || "Sri Lanka",
        whatsapp: document.getElementById("newStoreWhatsapp").value.trim(),
        email: document.getElementById("newStoreEmail").value.trim()
      })
    });
    const data = await resp.json();
    if (data.ok) {
      document.getElementById("newStoreName").value = "";
      document.getElementById("newStoreWebsite").value = "";
      document.getElementById("newStoreWhatsapp").value = "";
      document.getElementById("newStoreEmail").value = "";
      showBanner(`Added bookstore "${name}" to Booksellers & Booklist.`);
      logMsg(`Added bookstore "${name}" to Google Sheet.`);
      await reloadSheetData();
    } else showBanner("Could not add bookstore: " + data.error, true);
  }

  async function submitMarkBought() {
    const rowNum = parseInt(document.getElementById("boughtBookSelect").value, 10);
    const book = allBooks.find(b => b.row === rowNum);
    if (!book) { showBanner("Select a book to mark as bought.", true); return; }
    const purchasedFrom = document.getElementById("boughtStoreSelect").value;
    const boughtPrice = document.getElementById("boughtPriceInput").value;

    const resp = await fetch("/api/books/bought", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        row: book.row, title: book.title, purchased_from: purchasedFrom,
        bought_price: boughtPrice === "" ? null : parseFloat(boughtPrice)
      })
    });
    const data = await resp.json();
    if (data.ok) {
      document.getElementById("boughtPriceInput").value = "";
      showBanner(`Marked "${book.title}" as bought.`);
      logMsg(`Marked "${book.title}" as bought.`);
      await reloadSheetData();
    } else showBanner("Could not mark as bought: " + data.error, true);
  }

  function renderResults() {
    const tbody = document.getElementById("resultsBody");
    if (!currentResults.length) {
      tbody.innerHTML = "<tr><td colspan='7'>No results saved yet.</td></tr>";
      return;
    }
    tbody.innerHTML = currentResults.map(r => `
      <tr>
        <td>${r.row}</td>
        <td><strong>${r.title}</strong></td>
        <td>
          <strong>${r.store || "amazon.in"}</strong>
          ${r.store_url ? `<div style="font-size:11.5px;"><a href="${r.store_url}" target="_blank" style="color:#c084fc;">${r.store_url}</a></div>` : ""}
        </td>
        <td>${r.is_hardback ? '<span class="badge-hb">Hardback</span>' : '<span class="badge-pb">Paperback</span>'}</td>
        <td>${r.raw_price ?? "-"} ${r.currency ?? ""}</td>
        <td><strong>${r.lkr_price ?? "-"}</strong></td>
        <td>${r.notes ?? ""}</td>
      </tr>
    `).join("");
  }

  async function syncSheet() {
    if (!currentResults.length) { showBanner("No results to sync yet.", true); return; }
    const resp = await fetch("/api/sync", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ default_store: selectedStore.name, results: currentResults })
    });
    const data = await resp.json();
    if (data.ok) {
      const msg = `Synced ${data.synced_count || currentResults.length} result(s) to Google Sheet (${(data.synced_stores || []).join(", ")}).`;
      showBanner(msg, false); logMsg(msg);
      await reloadSheetData();
    } else {
      showBanner("Sync failed: " + data.error, true); logMsg("Sync failed: " + data.error);
    }
  }

  async function clearResults() {
    await fetch("/api/clear", { method: "POST" });
    currentResults = []; renderResults(); updateStats();
    showBanner("Cleared saved results.json.", false); logMsg("Cleared saved results.json.");
  }

  async function reloadSheetData() {
    logMsg("Refreshing books, bookstores & API keys...");
    const res = await fetch("/api/init");
    if (res.status === 401) {
      window.location.href = "/login";
      return;
    }
    const data = await res.json();
    apiKeys = data.keys || [];
    stores = data.stores || [];
    allBooks = data.books || [];
    currentResults = data.results || [];
    renderApiKeys();
    renderResults();
    updateStats();
    populateCompareAndManageSelectors();

    const defaultMatch = stores.find(s => s.name === selectedStore.name) || stores.find(s => s.name === "amazon.in") || stores[0];
    if (defaultMatch) await chooseStore(defaultMatch);
    else renderMissingBooks();
    logMsg(`Loaded ${stores.length} bookstores and ${allBooks.length} books.`);
  }

  reloadSheetData();
</script>
</body>
</html>
"""


@app.route("/login", methods=["GET", "POST"])
def login():
  error = ""
  if request.method == "POST":
    entered = request.form.get("passcode", "")
    if APP_PASSCODE and secrets.compare_digest(entered, APP_PASSCODE):
      session["authenticated"] = True
      return redirect(url_for("home"))
    error = "Incorrect passcode."
  return render_template_string(LOGIN_HTML, error=error)


@app.route("/logout")
def logout():
  session.clear()
  return redirect(url_for("login"))


@app.route("/")
@login_required
def home():
  return render_template_string(HTML_PAGE)


@app.route("/api/stop", methods=["POST"])
@login_required
def api_stop():
  stop_requested.set()
  return jsonify({"ok": True, "stopping": True})


@app.route("/api/isbn-lookup")
@login_required
def api_isbn_lookup():
  title = request.args.get("title", "")
  author = request.args.get("author", "")
  return jsonify(lookup_paperback_isbn(title=title, author=author))


@app.route("/api/keys", methods=["POST"])
@login_required
def api_add_key():
  body = request.get_json(force=True) or {}
  label = (body.get("label") or "").strip() or "New Account"
  key = (body.get("key") or "").strip()
  if not key:
    return jsonify({"ok": False, "error": "Empty key"}), 400

  keys = load_api_keys()
  keys.append({"label": label, "key": key})
  save_api_keys(keys)
  return jsonify({"ok": True, "keys": mask_keys_list(keys)})


@app.route("/api/keys/<int:key_idx>", methods=["PUT", "DELETE"])
@login_required
def api_update_or_delete_key(key_idx: int):
  keys = load_api_keys()
  if key_idx < 0 or key_idx >= len(keys):
    return jsonify({"ok": False, "error": "Key index out of range"}), 404

  if request.method == "DELETE":
    keys.pop(key_idx)
    save_api_keys(keys)
    return jsonify({"ok": True, "keys": mask_keys_list(keys)})

  body = request.get_json(force=True) or {}
  new_label = (body.get("label") or "").strip()
  new_key = (body.get("key") or "").strip()

  if new_label:
    keys[key_idx]["label"] = new_label
  if new_key:
    keys[key_idx]["key"] = new_key

  save_api_keys(keys)
  return jsonify({"ok": True, "keys": mask_keys_list(keys)})


@app.route("/api/init")
@login_required
def api_init():
  keys = load_api_keys()
  masked_keys = mask_keys_list(keys)

  stores = []
  books = []
  try:
    resp = requests.get(WEBHOOK_URL, timeout=25)
    data = resp.json()
    if data.get("ok"):
      books = data.get("books") or []
      seller_map = {s["name"].lower(): s for s in (data.get("sellers") or [])}
      seen = set()

      for col in data.get("store_columns") or []:
        seen.add(col.lower())
        s_info = seller_map.get(col.lower(), {})
        raw_site = s_info.get("website") or KNOWN_STORE_META.get(col, {}).get(
            "url", ""
        )
        website = normalize_url(raw_site)
        currency = detect_currency(website, s_info.get("country", ""), col)
        stores.append({"name": col, "website": website, "currency": currency})

      for s in data.get("sellers") or []:
        if s["name"].lower() not in seen:
          website = normalize_url(s.get("website", ""))
          currency = detect_currency(
              website, s.get("country", ""), s["name"]
          )
          stores.append(
              {"name": s["name"], "website": website, "currency": currency}
          )
  except Exception as exc:
    print("Warning: could not fetch live sheet data:", exc)

  results = load_saved_results()
  for r in results:
    r.setdefault("store", "amazon.in")
    r.setdefault("store_url", "https://www.amazon.in")

  return jsonify({
      "keys": masked_keys,
      "stores": stores,
      "books": books,
      "results": results,
  })


@app.route("/api/rate")
@login_required
def api_rate():
  return jsonify(get_live_rate_to_lkr(request.args.get("currency", "LKR")))


@app.route("/api/books/add", methods=["POST"])
@login_required
def api_add_book():
  body = request.get_json(force=True) or {}
  try:
    res = add_book_to_sheet(
        title=body.get("title", ""),
        author=body.get("author", ""),
        isbn=body.get("isbn", ""),
        publisher=body.get("publisher", ""),
    )
    return jsonify(res)
  except Exception as exc:
    return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/stores/add", methods=["POST"])
@login_required
def api_add_store():
  body = request.get_json(force=True) or {}
  try:
    res = add_store_to_sheet(
        name=body.get("name", ""),
        website=body.get("website", ""),
        country=body.get("country", "Sri Lanka"),
        contact_person=body.get("contact_person", ""),
        whatsapp=body.get("whatsapp", ""),
        email=body.get("email", ""),
    )
    return jsonify(res)
  except Exception as exc:
    return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/books/bought", methods=["POST"])
@login_required
def api_mark_bought():
  body = request.get_json(force=True) or {}
  try:
    res = mark_book_bought(
        row=int(body.get("row") or 0),
        title=body.get("title", ""),
        purchased_from=body.get("purchased_from", ""),
        bought_price=body.get("bought_price"),
    )
    return jsonify(res)
  except Exception as exc:
    return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/check", methods=["POST"])
@login_required
def api_check():
  if not run_lock.acquire(blocking=False):
    return (
        jsonify({
            "ok": False,
            "error": (
                "A price check is already running. Click Stop Run & Keep Found"
                " first."
            ),
            "results": load_saved_results(),
        }),
        409,
    )

  try:
    stop_requested.clear()

    body = request.get_json(force=True) or {}
    books = body.get("books") or []
    watchlist = body.get("watchlist") or []
    store_name = body.get("store_name") or "amazon.in"
    store_url = body.get("store_url") or "https://www.amazon.in"
    currency = body.get("currency") or "INR"
    rate = float(body.get("rate") or 1.0)
    model_name = body.get("model") or DEFAULT_MODEL
    key_index = int(body.get("key_index") or 0)
    auto_switch = bool(body.get("auto_switch_key", True))

    keys = load_api_keys()
    if not keys:
      return (
          jsonify({
              "ok": False,
              "error": "No API keys saved.",
              "results": load_saved_results(),
          }),
          400,
      )
    if key_index < 0 or key_index >= len(keys):
      key_index = 0

    existing = load_saved_results()
    by_key = {
        f"{item.get('row')}::{item.get('store', 'amazon.in')}": item
        for item in existing
    }
    bonus_total = 0
    stop_reason = ""
    stopped_by_user = False

    for book in books:
      if stop_requested.is_set():
        stopped_by_user = True
        break

      completed_book = False
      attempts = 0
      max_attempts = (len(keys) * 2) if auto_switch else 1

      while attempts < max_attempts:
        if stop_requested.is_set():
          stopped_by_user = True
          break

        current_key = keys[key_index]["key"]
        try:
          main_res, bonus_list = asyncio.run(
              run_browser_price_check(
                  book,
                  store_name,
                  store_url,
                  currency,
                  rate,
                  model_name,
                  current_key,
                  watchlist,
              )
          )
          by_key[f"{main_res['row']}::{store_name}"] = main_res
          for b_item in bonus_list:
            b_key = f"{b_item['row']}::{store_name}"
            if b_key not in by_key:
              by_key[b_key] = b_item
              bonus_total += 1

          merged = sorted(
              by_key.values(),
              key=lambda x: (int(x.get("row", 0)), x.get("store", "")),
          )
          save_results(merged)
          completed_book = True
          break
        except Exception as exc:
          msg = str(exc)
          if "STOPPED_BY_USER" in msg or stop_requested.is_set():
            stopped_by_user = True
            break
          attempts += 1
          is_switchable = (
              "QUOTA_429" in msg or "AUTH_401" in msg or "OVERLOAD_503" in msg
          )
          if auto_switch and attempts < max_attempts and is_switchable:
            if "OVERLOAD_503" in msg:
              time.sleep(2)
            old_label = keys[key_index]["label"]
            key_index = (key_index + 1) % len(keys)
            print(
                f"[Auto-Switch] {old_label} hit {msg.split(':', 1)[0]},"
                f" switching to {keys[key_index]['label']}..."
            )
            continue
          merged = sorted(
              by_key.values(),
              key=lambda x: (int(x.get("row", 0)), x.get("store", "")),
          )
          save_results(merged)
          stop_reason = (
              f"Stopped on '{book['title']}' ({keys[key_index]['label']}):"
              f" {msg}"
          )
          break

      if stopped_by_user or stop_reason or not completed_book:
        break

    merged = sorted(
        by_key.values(),
        key=lambda x: (int(x.get("row", 0)), x.get("store", "")),
    )
    summary_msg = (
        f"Stopped early ({len(merged)} saved result(s) ready)."
        if (stopped_by_user or stop_reason)
        else (
            f"Finished checking {store_name} ({len(merged)} saved result(s),"
            f" {bonus_total} bonus)."
        )
    )
    send_windows_notification("Book Price Helper", summary_msg)

    if stopped_by_user:
      return jsonify({
          "ok": True,
          "stopped_by_user": True,
          "results": merged,
          "bonus_count": bonus_total,
          "active_key_index": key_index,
      })

    if stop_reason:
      return jsonify({
          "ok": False,
          "error": stop_reason,
          "results": merged,
          "bonus_count": bonus_total,
          "active_key_index": key_index,
      })

    return jsonify({
        "ok": True,
        "results": merged,
        "bonus_count": bonus_total,
        "active_key_index": key_index,
    })
  finally:
    run_lock.release()


@app.route("/api/sync", methods=["POST"])
@login_required
def api_sync():
  body = request.get_json(force=True) or {}
  default_store = body.get("default_store") or "amazon.in"
  results = body.get("results")
  if results is None:
    results = load_saved_results()

  grouped = {}
  for item in results:
    col = item.get("store") or default_store
    grouped.setdefault(col, []).append(item)

  try:
    for col, items in grouped.items():
      sync_results_to_sheet(items, store=col)
    return jsonify({
        "ok": True,
        "synced_stores": list(grouped.keys()),
        "synced_count": len(results),
    })
  except Exception as exc:
    return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/clear", methods=["POST"])
@login_required
def api_clear():
  save_results([])
  return jsonify({"ok": True})

try:
    from shelfvibe_ui import (
        LOGIN_STAGE_CSS,
        LOGIN_SHELF_HTML,
        LOGIN_SHELF_END_AND_SCRIPT,
        SIDEBAR_AND_NAV_SNIPPET,
    )

    @app.after_request
    def _inject_shelfvibe_ui(response):
        content_type = response.headers.get("Content-Type", "")
        if "text/html" not in content_type or response.status_code != 200:
            return response
        html = response.get_data(as_text=True)
        if 'name="passcode"' in html and "sv-login-stage" not in html:
            html = html.replace("</head>", f"{LOGIN_STAGE_CSS}\n</head>", 1)
            if "<form" in html:
                html = html.replace("<form", f"{LOGIN_SHELF_HTML}<form", 1)
                html = html.replace("</form>", f"</form>{LOGIN_SHELF_END_AND_SCRIPT}", 1)
            response.set_data(html)
        elif "sv-sidebar-drawer" not in html and "</body>" in html:
            html = html.replace("</body>", f"{SIDEBAR_AND_NAV_SNIPPET}\n</body>", 1)
            response.set_data(html)
        return response
except Exception as _ui_err:
    print(f"ShelfVibe UI hook skipped: {_ui_err}")

@app.after_request
def _fix_select_stores_missing_price(response):
    content_type = response.headers.get("Content-Type", "")
    if "text/html" not in content_type or response.status_code != 200:
        return response
    html = response.get_data(as_text=True)
    marker = "<!-- sv-missing-price-fix -->"
    if marker in html or "</body>" not in html:
        return response

    fix_script = f"""
    {marker}
    <script>
    (function () {{
      function isMissingPriceText(text) {{
        const t = (text || "").replace(/\\s+/g, " ").trim().toLowerCase();
        if (!t) return false;
        return (
          t.includes("no price") ||
          t.includes("sheet: -") ||
          t.includes("sheet: —") ||
          t.includes("sheet: n/a") ||
          t.endsWith(": - lkr") ||
          t.endsWith(": — lkr") ||
          t === "- lkr" ||
          t === "—" ||
          t === "-"
        );
      }}

      function updateSelectedCount() {{
        const storeList = document.querySelector("#storeList, #storesList, .store-list, .bookstore-list") || document;
        const boxes = Array.from(storeList.querySelectorAll('input[type="checkbox"]'));
        const checkedCount = boxes.filter((cb) => cb.checked).length;
        const heading = Array.from(document.querySelectorAll("h1, h2, h3, h4, label, span, div")).find((el) =>
          (el.textContent || "").includes("Select Bookstores to Check")
        );
        if (heading) {{
          heading.innerHTML = heading.innerHTML.replace(/\\(\\d+\\s+selected\\)/i, `(${{checkedCount}} selected)`);
        }}
      }}

      function selectMissingPriceStores() {{
        const storeList = document.querySelector("#storeList, #storesList, .store-list, .bookstore-list") || document;
        const checkboxes = Array.from(storeList.querySelectorAll('input[type="checkbox"]'));
        let matchedAny = false;

        checkboxes.forEach((cb) => {{
          const row = cb.closest("tr, li, .store-row, .bookstore-item, .checkbox-row, label, div") || cb.parentElement;
          const rowText = row ? (row.innerText || row.textContent || "") : "";
          const shouldCheck = isMissingPriceText(rowText);

          if (shouldCheck) {{
            matchedAny = true;
            if (!cb.checked) {{
              cb.checked = true;
              cb.dispatchEvent(new Event("change", {{ bubbles: true }}));
              cb.dispatchEvent(new Event("input", {{ bubbles: true }}));
            }}
          }} else if (cb.checked) {{
            cb.checked = false;
            cb.dispatchEvent(new Event("change", {{ bubbles: true }}));
            cb.dispatchEvent(new Event("input", {{ bubbles: true }}));
          }}
        }});

        if (matchedAny) {{
          updateSelectedCount();
        }}
      }}

      document.addEventListener("click", function (event) {{
        const btn = event.target.closest("button, a, [role='button']");
        if (!btn) return;
        const label = (btn.innerText || btn.textContent || "").trim().toLowerCase();
        if (label.includes("select stores missing price")) {{
          setTimeout(selectMissingPriceStores, 30);
        }}
      }}, true);
    }})();
    </script>
    """
    response.set_data(html.replace("</body>", f"{fix_script}\n</body>", 1))
    return response

if __name__ == "__main__":
  print(
      "Open http://127.0.0.1:5000 locally or via your Tailscale IP on port"
      " 5000."
  )
  app.run(host="0.0.0.0", port=5000, debug=False)