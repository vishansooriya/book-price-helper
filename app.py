import asyncio
import json
import os
import subprocess
import threading
import time
import requests
from flask import Flask, jsonify, render_template_string, request

from sync_to_sheet import WEBHOOK_URL, sync_results_to_sheet

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_FILE = os.path.join(BASE_DIR, "results.json")
KEYS_FILE = os.path.join(BASE_DIR, "api_keys.json")
DEFAULT_MODEL = "gemini-3.5-flash-lite"

stop_requested = threading.Event()

KNOWN_STORE_META = {
    "amazon.in": {"url": "https://www.amazon.in", "currency": "INR"},
    "amazon.com": {"url": "https://www.amazon.com", "currency": "USD"},
    "Simon & Schuster India": {"url": "https://www.simonandschuster.co.in", "currency": "INR"},
    "Sapna Infoway Pvt Ltd.": {"url": "https://www.sapnaonline.com", "currency": "INR"},
    "CommonFolks": {"url": "https://www.commonfolks.in", "currency": "INR"},
    "Books Kinokuniya": {"url": "https://singapore.kinokuniya.com", "currency": "SGD"},
    "Books Kinokuniya UAE": {"url": "https://uae.kinokuniya.com", "currency": "AED"},
    "AbeBooks": {"url": "https://www.abebooks.com", "currency": "USD"},
    "BookScouter": {"url": "https://bookscouter.com", "currency": "USD"},
    "Just Great Books": {"url": "https://www.justgreatbooks.com", "currency": "USD"},
    "Flatiron Books": {"url": "https://us.macmillan.com/flatironbooks", "currency": "USD"},
    "Half Price Books": {"url": "https://www.hpb.com", "currency": "USD"},
    "Alibris": {"url": "https://www.alibris.com", "currency": "USD"},
    "Thriftbooks": {"url": "https://www.thriftbooks.com", "currency": "USD"},
    "TINO Books": {"url": "https://tinobooks.com", "currency": "USD"},
    "Boom Metro Vietnam": {"url": "https://boommetro.com", "currency": "VND"},
    "Fictionary": {"url": "https://fictionary.com", "currency": "USD"},
    "Books Mandala": {"url": "https://booksmandala.com", "currency": "NPR"},
    "Bedford Books": {"url": "https://www.bedfordbooks.com", "currency": "USD"},
    "Liberty Bookstore": {"url": "https://www.libertybookstore.com", "currency": "USD"},
}


def send_windows_notification(title: str, message: str) -> None:
    """Shows a native Windows 10/11 toast notification without extra packages."""
    safe_title = title.replace("'", "''")
    safe_msg = message.replace("'", "''")
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
        "$textNodes = $template.GetElementsByTagName('text'); "
        f"$textNodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}')) > $null; "
        f"$textNodes.Item(1).AppendChild($template.CreateTextNode('{safe_msg}')) > $null; "
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Book Price Helper').Show($toast);"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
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

    fallback = {"INR": 3.5823, "USD": 300.0, "AED": 81.7, "GBP": 385.0, "SGD": 225.0, "NPR": 2.24, "VND": 0.012}
    return {"ok": True, "currency": cur, "rate": fallback.get(cur, 1.0), "source": "Fallback rate (offline)"}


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


async def run_browser_price_check(book, store_name, store_url, currency, rate, model_name, api_key, watchlist):
    from browser_use import Agent, Browser, ChatGoogle  # type: ignore

    title = book["title"]
    isbn = book.get("isbn", "")
    author = book.get("author", "")
    query_text = f"ISBN '{isbn}' or title '{title}'" + (f" by {author}" if author else "")

    watch_lines = "\n".join(
        f"- Row {w['row']}: {w['title']}" + (f" (ISBN: {w['isbn']})" if w.get("isbn") else "")
        for w in watchlist[:40]
        if int(w["row"]) != int(book["row"])
    )

    bonus_instruction = ""
    if watch_lines:
        bonus_instruction = (
            f"\nBONUS WATCHLIST CHECK (NO EXTRA CLICKS): While looking at the search results or product page "
            f"for the main book above, if ANY of these other wanted books appear clearly on the current page "
            f"with an exact standalone physical price, include them in 'extra_matches' without opening extra pages:\n"
            f"{watch_lines}\n"
        )

    task = (
        f"Go to {store_url} and search for {query_text}. "
        f"Do NOT call js() or cdp() to inspect DOM/HTML; use standard browser input/click actions or navigate directly to the site's search URL (for example on OpenCart/luminex.lk, use {store_url}/index.php?route=product/search&search=...). "
        f"Find a standalone physical book listing ONLY (strictly IGNORE Kindle eBooks, Audiobooks, Audible, "
        f"and multi-part box sets unless asked). "
        f"Check Paperback price first if available, and also check Hardback price if available. "
        f"Prefer Paperback, EXCEPT if Hardback is cheaper than Paperback (or Paperback is unavailable and Hardback is available), "
        f"select Hardback and set is_hardback=true. "
        f"{bonus_instruction}"
        f"Return ONLY valid JSON with keys: "
        f"found (bool), format ('Paperback' or 'Hardback' or ''), is_hardback (bool), "
        f"raw_price (number or null), currency ('{currency}'), matched_title (str), notes (str), "
        f"extra_matches (list of objects with keys: row (int), title (str), format (str), is_hardback (bool), raw_price (number))."
    )

    llm = ChatGoogle(model=model_name, api_key=api_key)
    browser = Browser("chromium")
    agent = Agent(task=task, llm=llm, browser=browser)
    history = await agent.run(max_steps=20)

    err_str = " ".join(str(e) for e in (history.errors() or []) if e)
    final_raw = (history.final_result() or "").strip()

    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "Quota exceeded" in err_str:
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
        raise RuntimeError("AUTH_401: Invalid or disabled API key — " + err_str[:240])
    if "404" in err_str or "NOT_FOUND" in err_str:
        raise RuntimeError("MODEL_404: " + err_str[:240])
    if not final_raw and err_str:
        raise RuntimeError("AGENT_ERROR: Search did not complete — " + err_str[:240])

    parsed = parse_agent_json(final_raw)
    if not parsed and err_str:
        raise RuntimeError("AGENT_ERROR: No valid result returned — " + err_str[:240])

    def build_entry(row_num, b_title, b_isbn, item_dict, is_bonus=False):
        raw_p = item_dict.get("raw_price")
        det_cur = (item_dict.get("currency") or currency).upper()
        is_hb = bool(item_dict.get("is_hardback", False))
        fmt = item_dict.get("format") or ("Hardback" if is_hb else "Paperback")
        lkr_p = None
        if raw_p is not None:
            p_num = float(raw_p)
            lkr_p = round(p_num, 2) if det_cur == "LKR" else round(p_num * float(rate), 2)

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
            if e_row in watch_by_row and e_row != int(book["row"]) and extra.get("raw_price") is not None:
                w_book = watch_by_row[e_row]
                bonus_results.append(
                    build_entry(e_row, w_book["title"], w_book.get("isbn", ""), extra, is_bonus=True)
                )
        except Exception:
            continue

    return main_res, bonus_results


HTML_PAGE = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Book Price Helper UI</title>
  <style>
    body { font-family: Segoe UI, Arial, sans-serif; max-width: 1140px; margin: 22px auto; padding: 0 16px; background: #f4f6f9; color: #1f2937; }
    h1 { margin-bottom: 4px; }
    .sub { color: #4b5563; margin-bottom: 16px; }
    .card { background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 18px; margin-bottom: 18px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
    .grid-3 { display: grid; grid-template-columns: 1.4fr 1fr 1fr; gap: 14px; margin-bottom: 14px; }
    .api-bar { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 9px; padding: 12px; margin-bottom: 14px; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }
    label { display: block; font-weight: 600; font-size: 13px; margin-bottom: 5px; color: #374151; }
    input, select { width: 100%; box-sizing: border-box; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 13.5px; background: #fff; }
    .inline-input { width: auto; }
    button { padding: 8px 14px; border: none; border-radius: 7px; font-weight: 600; cursor: pointer; font-size: 13.5px; }
    .btn-primary { background: #2563eb; color: #fff; }
    .btn-success { background: #059669; color: #fff; }
    .btn-danger { background: #dc2626; color: #fff; }
    .btn-secondary { background: #e5e7eb; color: #111827; }
    .btn-sm { padding: 6px 10px; font-size: 12.5px; }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    .store-meta { font-size: 12.5px; color: #2563eb; margin-top: 5px; word-break: break-all; }
    .rate-meta { font-size: 12px; color: #059669; margin-top: 5px; }
    .autocomplete-wrap { position: relative; }
    .suggestions { position: absolute; z-index: 50; left: 0; right: 0; top: 100%; background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; max-height: 240px; overflow-y: auto; box-shadow: 0 8px 20px rgba(0,0,0,0.12); display: none; }
    .suggestion-item { padding: 8px 11px; cursor: pointer; border-bottom: 1px solid #f1f5f9; font-size: 13.5px; }
    .suggestion-item:hover { background: #eff6ff; }
    .suggestion-url { font-size: 12px; color: #64748b; }
    .book-list { max-height: 250px; overflow-y: auto; border: 1px solid #e5e7eb; border-radius: 8px; padding: 8px 12px; background: #fafafa; }
    .book-item { padding: 6px 2px; border-bottom: 1px solid #f1f5f9; font-size: 13.5px; display: flex; align-items: center; gap: 8px; }
    .book-item input[type="checkbox"] { width: auto; }
    .pill { background: #eef2ff; color: #3730a3; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }
    .banner { display: none; padding: 10px 14px; border-radius: 8px; margin-top: 10px; font-size: 13.5px; font-weight: 600; }
    .banner-info { background: #eff6ff; border: 1px solid #bfdbfe; color: #1e40af; }
    .banner-warn { background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13.5px; }
    th, td { border-bottom: 1px solid #e5e7eb; padding: 8px 10px; text-align: left; vertical-align: top; }
    th { background: #f3f4f6; }
    .badge-hb { background: #fef3c7; color: #92400e; padding: 2px 7px; border-radius: 999px; font-size: 12px; font-weight: 600; }
    .badge-pb { background: #e0f2fe; color: #075985; padding: 2px 7px; border-radius: 999px; font-size: 12px; font-weight: 600; }
    pre { background: #111827; color: #f9fafb; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 12.5px; max-height: 180px; }
  </style>
</head>
<body>
  <h1>Book Price Helper</h1>
  <div class="sub">Stop anytime and keep found prices, get a Windows popup when runs finish, and sync to Google Sheets.</div>

  <div class="card">
    <div class="api-bar">
      <div class="row" style="margin-bottom: 6px;">
        <div style="min-width: 260px;">
          <label>Active Google AI Studio API Key</label>
          <select id="apiKeySelect"></select>
        </div>
        <div style="padding-top: 18px;">
          <label style="font-weight: 500; display:flex; align-items:center; gap:6px; cursor:pointer;">
            <input id="autoSwitchKey" type="checkbox" checked style="width:auto;" />
            Auto-switch to next saved key if daily quota runs out or model is busy
          </label>
        </div>
      </div>
      <div class="row" style="margin-bottom: 0;">
        <input id="newKeyLabel" class="inline-input" type="text" placeholder="Account label (e.g. Account 2)" style="width: 190px;" />
        <input id="newKeyVal" class="inline-input" type="password" placeholder="Paste AIzaSy... or AQ... API key" style="width: 340px;" />
        <button class="btn-secondary btn-sm" type="button" onclick="saveNewKey()">+ Save API Key</button>
      </div>
    </div>

    <div class="grid-3">
      <div class="autocomplete-wrap">
        <label>1. Bookstore (type name or click to browse)</label>
        <input id="storeSearch" type="text" placeholder="Type e.g. amazon, Sarasavi, MO..." autocomplete="off"
               onfocus="showSuggestions()" oninput="filterStores()" />
        <div id="storeSuggestions" class="suggestions"></div>
        <div id="selectedStoreInfo" class="store-meta">Selected: amazon.in — https://www.amazon.in</div>
      </div>

      <div>
        <label>2. Live Rate to LKR (<span id="currencyCode">INR</span> -> LKR)</label>
        <div style="display:flex; gap:6px;">
          <input id="rate" type="number" step="0.0001" value="3.5823" />
          <button class="btn-secondary btn-sm" type="button" onclick="refreshLiveRate()">Live</button>
        </div>
        <div id="rateInfo" class="rate-meta">Loading live rate...</div>
      </div>

      <div>
        <label>3. Gemini Model</label>
        <select id="model">
          <option value="gemini-3.5-flash-lite" selected>gemini-3.5-flash-lite (Fastest / Low cost)</option>
          <option value="gemini-3.8-flash">gemini-3.8-flash (Latest / High accuracy)</option>
        </select>
      </div>
    </div>

    <div style="margin-top: 10px;">
      <div class="row" style="justify-content: space-between; margin-bottom: 6px;">
        <div>
          <strong style="font-size:15px;">4. Unbought Books Missing Price for <span id="activeStoreLabel" class="pill">amazon.in</span></strong>
          <span id="missingCount" style="font-size:13px; color:#4b5563; margin-left:6px;"></span>
        </div>
        <div class="row" style="margin-bottom:0; gap:6px;">
          <input id="bookFilter" class="inline-input" type="text" placeholder="Filter books..." style="width:165px; padding:6px 9px;" oninput="renderMissingBooks()" />
          <button class="btn-secondary btn-sm" type="button" onclick="selectTopN(3)">Select Next 3</button>
          <button class="btn-secondary btn-sm" type="button" onclick="selectTopN(5)">Select Next 5</button>
          <button class="btn-secondary btn-sm" type="button" onclick="clearSelection()">Clear</button>
          <button class="btn-secondary btn-sm" type="button" onclick="reloadSheetData()">Refresh Sheet</button>
        </div>
      </div>
      <div id="booksContainer" class="book-list">Loading live books from Google Sheet...</div>
    </div>

    <div style="margin-top: 16px;">
      <strong style="font-size:14px;">5. Or Add Custom Book(s) Quickly</strong>
      <div class="row" style="margin-top:6px;">
        <input id="customRow" class="inline-input" type="number" placeholder="Sheet Row #" style="width:115px;" />
        <input id="customTitle" class="inline-input" type="text" placeholder="Book Title (e.g. Dark Matter)" style="width:250px;" />
        <input id="customIsbn" class="inline-input" type="text" placeholder="ISBN (optional)" style="width:170px;" />
        <button class="btn-secondary" type="button" onclick="addCustomBook()">+ Add to Queue</button>
      </div>
      <div id="queuedCustom" style="font-size:13px; color:#2563eb; margin-bottom:10px;"></div>
    </div>

    <div class="row" style="margin-top: 10px;">
      <button id="checkBtn" class="btn-primary" type="button" onclick="checkPrices()">Check Prices Now</button>
      <button id="stopBtn" class="btn-danger" type="button" onclick="stopRun()" disabled>Stop Run & Show Found</button>
      <button id="syncBtn" class="btn-success" type="button" onclick="syncSheet()">Sync Results to Google Sheet</button>
      <span id="statusText" style="font-size:14px; font-weight:600; color:#2563eb;"></span>
    </div>

    <div id="runBanner" class="banner"></div>
  </div>

  <div class="card">
    <div class="row" style="justify-content: space-between; margin-bottom: 4px;">
      <h3 style="margin:0;">Current Results (<code>results.json</code>)</h3>
      <button class="btn-secondary btn-sm" type="button" onclick="clearResults()">Clear Saved Results</button>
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

  <div class="card">
    <h3 style="margin-top:0;">Activity Log</h3>
    <pre id="logBox">Ready.</pre>
  </div>

<script>
  let apiKeys = [];
  let stores = [];
  let allBooks = [];
  let selectedStore = { name: "amazon.in", website: "https://www.amazon.in", currency: "INR" };
  let customBooks = [];
  let currentResults = [];
  let selectedRows = new Set();

  function logMsg(msg) {
    const box = document.getElementById("logBox");
    box.textContent += "\\n" + msg;
    box.scrollTop = box.scrollHeight;
  }

  function showBanner(text, isWarn = false) {
    const b = document.getElementById("runBanner");
    b.className = "banner " + (isWarn ? "banner-warn" : "banner-info");
    b.textContent = text;
    b.style.display = "block";
  }

  function renderApiKeys() {
    const sel = document.getElementById("apiKeySelect");
    if (!apiKeys.length) {
      sel.innerHTML = `<option value="-1">No API key saved yet — paste one below</option>`;
      return;
    }
    sel.innerHTML = apiKeys.map((k, idx) =>
      `<option value="${idx}">${k.label} (${k.masked})</option>`
    ).join("");
  }

  async function saveNewKey() {
    const label = document.getElementById("newKeyLabel").value.trim() || `Account ${apiKeys.length + 1}`;
    const key = document.getElementById("newKeyVal").value.trim();
    if (!key) {
      showBanner("Paste your Google AI Studio API key first.", true);
      return;
    }
    const resp = await fetch("/api/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label, key })
    });
    const data = await resp.json();
    if (data.ok) {
      apiKeys = data.keys;
      renderApiKeys();
      document.getElementById("apiKeySelect").value = String(apiKeys.length - 1);
      document.getElementById("newKeyLabel").value = "";
      document.getElementById("newKeyVal").value = "";
      logMsg(`Saved and selected API key: ${label}`);
      showBanner(`Saved API key "${label}".`);
    }
  }

  function showSuggestions() {
    filterStores();
    document.getElementById("storeSuggestions").style.display = "block";
  }

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".autocomplete-wrap")) {
      document.getElementById("storeSuggestions").style.display = "none";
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
            <div class="suggestion-url">${s.website || "No website URL listed in Booksellers tab"}</div>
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
      : `Selected: <strong>${storeObj.name}</strong> (No website URL in sheet)`;
    document.getElementById("activeStoreLabel").textContent = storeObj.name;
    document.getElementById("currencyCode").textContent = storeObj.currency;

    selectedRows.clear();
    renderMissingBooks();
    await refreshLiveRate();
  }

  async function refreshLiveRate() {
    const cur = selectedStore.currency || "LKR";
    document.getElementById("rateInfo").textContent = `Fetching live ${cur} -> LKR rate...`;
    try {
      const resp = await fetch(`/api/rate?currency=${encodeURIComponent(cur)}`);
      const data = await resp.json();
      document.getElementById("rate").value = data.rate;
      document.getElementById("rateInfo").textContent = `${data.source}: 1 ${cur} = ${data.rate} LKR`;
    } catch (e) {
      document.getElementById("rateInfo").textContent = "Could not fetch live rate; edit manually.";
    }
  }

  function getMissingBooksForStore() {
    const col = selectedStore.name;
    const filterText = (document.getElementById("bookFilter").value || "").trim().toLowerCase();
    return allBooks.filter(b => {
      if (b.bought) return false;
      const existingPrice = b.prices ? b.prices[col] : "";
      if (existingPrice && String(existingPrice).trim() !== "") return false;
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
      container.innerHTML = "<em>Click Refresh Sheet to load your books from Google Sheets.</em>";
      return;
    }
    if (!missing.length) {
      container.innerHTML = `<em>All unbought books already have a price under <strong>${selectedStore.name}</strong>!</em>`;
      return;
    }

    container.innerHTML = missing.map(b => `
      <div class="book-item">
        <input type="checkbox" ${selectedRows.has(b.row) ? "checked" : ""} onchange="toggleRow(${b.row}, this.checked)" />
        <span><strong>Row ${b.row}:</strong> ${b.title} ${b.author ? "<span style='color:#6b7280'>by " + b.author + "</span>" : ""} ${b.isbn ? "<span style='color:#2563eb'>[" + b.isbn + "]</span>" : ""}</span>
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

  function clearSelection() {
    selectedRows.clear();
    renderMissingBooks();
  }

  function addCustomBook() {
    const row = parseInt(document.getElementById("customRow").value, 10);
    const title = document.getElementById("customTitle").value.trim();
    const isbn = document.getElementById("customIsbn").value.trim();
    if (!row || !title) {
      showBanner("Enter both a Sheet Row # and a Book Title.", true);
      return;
    }
    customBooks.push({ row, title, isbn, author: "" });
    document.getElementById("customRow").value = "";
    document.getElementById("customTitle").value = "";
    document.getElementById("customIsbn").value = "";
    renderCustomQueue();
  }

  function renderCustomQueue() {
    document.getElementById("queuedCustom").textContent = customBooks.length
      ? "Custom books queued: " + customBooks.map(b => `Row ${b.row}: ${b.title}`).join(" | ")
      : "";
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
          ${r.store_url ? `<div style="font-size:11.5px;"><a href="${r.store_url}" target="_blank">${r.store_url}</a></div>` : ""}
        </td>
        <td>${r.is_hardback ? '<span class="badge-hb">Hardback</span>' : '<span class="badge-pb">Paperback</span>'}</td>
        <td>${r.raw_price ?? "-"} ${r.currency ?? ""}</td>
        <td><strong>${r.lkr_price ?? "-"}</strong></td>
        <td>${r.notes ?? ""}</td>
      </tr>
    `).join("");
  }

  async function reloadSheetData() {
    logMsg("Loading live books, bookstores & API keys...");
    const res = await fetch("/api/init");
    const data = await res.json();
    apiKeys = data.keys || [];
    stores = data.stores || [];
    allBooks = data.books || [];
    currentResults = data.results || [];
    renderApiKeys();
    renderResults();

    const defaultMatch = stores.find(s => s.name === selectedStore.name) || stores.find(s => s.name === "amazon.in") || stores[0];
    if (defaultMatch) await chooseStore(defaultMatch);
    else renderMissingBooks();
    logMsg(`Loaded ${stores.length} bookstores and ${allBooks.length} books.`);
  }

  async function stopRun() {
    document.getElementById("stopBtn").disabled = true;
    document.getElementById("statusText").textContent = "Stopping after current step and saving results...";
    await fetch("/api/stop", { method: "POST" });
    logMsg("Stop requested by user — saving found results...");
  }

  async function checkPrices() {
    const keyIndex = parseInt(document.getElementById("apiKeySelect").value, 10);
    if (isNaN(keyIndex) || keyIndex < 0) {
      showBanner("Save at least one Google AI Studio API key first.", true);
      return;
    }

    const pickedFromSheet = allBooks.filter(b => selectedRows.has(b.row));
    const booksToRun = [...pickedFromSheet, ...customBooks];
    if (!booksToRun.length) {
      showBanner("Select at least one book or add a custom book first.", true);
      return;
    }
    if (!selectedStore.website) {
      showBanner(`"${selectedStore.name}" has no website URL in your Booksellers tab.`, true);
      return;
    }

    const rate = parseFloat(document.getElementById("rate").value) || 1.0;
    const modelName = document.getElementById("model").value;
    const autoSwitch = document.getElementById("autoSwitchKey").checked;
    const missingWatchlist = getMissingBooksForStore();

    document.getElementById("checkBtn").disabled = true;
    document.getElementById("stopBtn").disabled = false;
    document.getElementById("statusText").textContent = `Checking ${booksToRun.length} book(s) on ${selectedStore.name}...`;
    showBanner(`Running check on ${selectedStore.name} (${modelName}). Click "Stop Run & Show Found" anytime to stop early and keep found results.`, false);
    logMsg(`Checking ${booksToRun.length} book(s) on ${selectedStore.name} using ${modelName}...`);

    try {
      const resp = await fetch("/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          books: booksToRun,
          watchlist: missingWatchlist,
          store_name: selectedStore.name,
          store_url: selectedStore.website,
          currency: selectedStore.currency,
          rate,
          model: modelName,
          key_index: keyIndex,
          auto_switch_key: autoSwitch
        })
      });
      const data = await resp.json();
      if (data.results) {
        currentResults = data.results;
        renderResults();
      }
      if (data.active_key_index !== undefined) {
        document.getElementById("apiKeySelect").value = String(data.active_key_index);
      }

      if (data.stopped_by_user) {
        customBooks = [];
        selectedRows.clear();
        renderCustomQueue();
        renderMissingBooks();
        logMsg(`Run stopped by user. ${currentResults.length} saved result(s) ready below.`);
        showBanner(`Run stopped early. Showing ${currentResults.length} saved result(s) found so far.`, true);
      } else if (!data.ok) {
        logMsg("Stopped early: " + data.error);
        showBanner(`Stopped early (${data.error}). Showing ${currentResults.length} saved result(s) found so far.`, true);
      } else {
        customBooks = [];
        selectedRows.clear();
        renderCustomQueue();
        renderMissingBooks();
        logMsg(`Finished! Bonus matches captured: ${data.bonus_count || 0}. Total results: ${currentResults.length}.`);
        showBanner(`Run complete! Total results ready: ${currentResults.length} (Bonus matches: ${data.bonus_count || 0}).`, false);
      }
    } catch (e) {
      logMsg("Request error: " + e);
      showBanner("Request error: " + e, true);
    } finally {
      document.getElementById("checkBtn").disabled = false;
      document.getElementById("stopBtn").disabled = true;
      document.getElementById("statusText").textContent = "";
    }
  }

  async function syncSheet() {
    if (!currentResults.length) {
      showBanner("No results to sync yet.", true);
      alert("No results to sync yet.");
      return;
    }
    document.getElementById("syncBtn").disabled = true;
    document.getElementById("statusText").textContent = "Syncing to Google Sheet...";
    try {
      const resp = await fetch("/api/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ default_store: selectedStore.name, results: currentResults })
      });
      const data = await resp.json();
      logMsg("Sheet sync response: " + JSON.stringify(data, null, 2));
      if (data.ok) {
        const storesText = (data.synced_stores || [selectedStore.name]).join(", ");
        const msg = `Confirmed: Synced ${data.synced_count || currentResults.length} result(s) to Google Sheet (${storesText}).`;
        showBanner(msg, false);
        alert(msg);
        await reloadSheetData();
      } else {
        const errMsg = "Sync failed: " + (data.error || "Unknown error");
        showBanner(errMsg, true);
        alert(errMsg);
      }
    } catch (e) {
      const errMsg = "Sync error: " + e;
      logMsg(errMsg);
      showBanner(errMsg, true);
      alert(errMsg);
    } finally {
      document.getElementById("syncBtn").disabled = false;
      document.getElementById("statusText").textContent = "";
    }
  }

  async function clearResults() {
    await fetch("/api/clear", { method: "POST" });
    currentResults = [];
    renderResults();
    logMsg("Cleared saved results.json.");
    showBanner("Cleared saved results.json.", false);
  }

  reloadSheetData();
</script>
</body>
</html>
"""


@app.route("/")
def home():
    return render_template_string(HTML_PAGE)


@app.route("/api/stop", methods=["POST"])
def api_stop():
    stop_requested.set()
    return jsonify({"ok": True, "stopping": True})


@app.route("/api/keys", methods=["POST"])
def api_add_key():
    body = request.get_json(force=True) or {}
    label = (body.get("label") or "").strip() or "New Account"
    key = (body.get("key") or "").strip()
    if not key:
        return jsonify({"ok": False, "error": "Empty key"}), 400

    keys = load_api_keys()
    keys.append({"label": label, "key": key})
    save_api_keys(keys)
    masked = [{"label": k["label"], "masked": k["key"][:6] + "..." + k["key"][-4:]} for k in keys]
    return jsonify({"ok": True, "keys": masked})


@app.route("/api/init")
def api_init():
    keys = load_api_keys()
    masked_keys = [{"label": k["label"], "masked": k["key"][:6] + "..." + k["key"][-4:]} for k in keys]

    stores = []
    books = []
    try:
        resp = requests.get(WEBHOOK_URL, timeout=25)
        data = resp.json()
        if data.get("ok"):
            books = data.get("books") or []
            seller_map = {s["name"].lower(): s for s in (data.get("sellers") or [])}
            seen = set()

            for col in (data.get("store_columns") or []):
                seen.add(col.lower())
                s_info = seller_map.get(col.lower(), {})
                raw_site = s_info.get("website") or KNOWN_STORE_META.get(col, {}).get("url", "")
                website = normalize_url(raw_site)
                currency = detect_currency(website, s_info.get("country", ""), col)
                stores.append({"name": col, "website": website, "currency": currency})

            for s in (data.get("sellers") or []):
                if s["name"].lower() not in seen:
                    website = normalize_url(s.get("website", ""))
                    currency = detect_currency(website, s.get("country", ""), s["name"])
                    stores.append({"name": s["name"], "website": website, "currency": currency})
    except Exception as exc:
        print("Warning: could not fetch live sheet data:", exc)

    results = load_saved_results()
    for r in results:
        r.setdefault("store", "amazon.in")
        r.setdefault("store_url", "https://www.amazon.in")

    return jsonify({"keys": masked_keys, "stores": stores, "books": books, "results": results})


@app.route("/api/rate")
def api_rate():
    return jsonify(get_live_rate_to_lkr(request.args.get("currency", "LKR")))


@app.route("/api/check", methods=["POST"])
def api_check():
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
        return jsonify({"ok": False, "error": "No API keys saved. Add one at the top of the page.", "results": load_saved_results()}), 400

    existing = load_saved_results()
    by_key = {f"{item.get('row')}::{item.get('store', 'amazon.in')}": item for item in existing}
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
                        book, store_name, store_url, currency, rate, model_name, current_key, watchlist
                    )
                )
                by_key[f"{main_res['row']}::{store_name}"] = main_res
                for b_item in bonus_list:
                    b_key = f"{b_item['row']}::{store_name}"
                    if b_key not in by_key:
                        by_key[b_key] = b_item
                        bonus_total += 1

                merged = sorted(by_key.values(), key=lambda x: (int(x.get("row", 0)), x.get("store", "")))
                save_results(merged)
                completed_book = True
                break
            except Exception as exc:
                msg = str(exc)
                attempts += 1
                is_switchable = ("QUOTA_429" in msg or "AUTH_401" in msg or "OVERLOAD_503" in msg)
                if auto_switch and attempts < max_attempts and is_switchable:
                    if "OVERLOAD_503" in msg:
                        time.sleep(2)
                    old_label = keys[key_index]["label"]
                    key_index = (key_index + 1) % len(keys)
                    print(f"[Auto-Switch] {old_label} hit {msg.split(':', 1)[0]}, switching to {keys[key_index]['label']}...")
                    continue
                merged = sorted(by_key.values(), key=lambda x: (int(x.get("row", 0)), x.get("store", "")))
                save_results(merged)
                stop_reason = f"Stopped on '{book['title']}' ({keys[key_index]['label']}): {msg}"
                break

        if stopped_by_user or stop_reason or not completed_book:
            break

    merged = sorted(by_key.values(), key=lambda x: (int(x.get("row", 0)), x.get("store", "")))
    summary_msg = (
        f"Stopped early ({len(merged)} saved result(s) ready)."
        if (stopped_by_user or stop_reason)
        else f"Finished checking {store_name} ({len(merged)} saved result(s), {bonus_total} bonus)."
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


@app.route("/api/sync", methods=["POST"])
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
        return jsonify({"ok": True, "synced_stores": list(grouped.keys()), "synced_count": len(results)})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/clear", methods=["POST"])
def api_clear():
    save_results([])
    return jsonify({"ok": True})


if __name__ == "__main__":
    print("Open http://127.0.0.1:5000 in your browser.")
    app.run(host="127.0.0.1", port=5000, debug=False)