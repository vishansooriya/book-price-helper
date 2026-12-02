import json
import os
import requests

WEBHOOK_URL = os.environ.get(
    "SHEET_WEBHOOK_URL",
    "https://script.google.com/macros/s/AKfycbyIAhJS5pK-sSrz4eE_fMrQIx1uXMoMvrjzSW2lPrXPCvzPVce_oSlEeErIfxLGmA1ugg/exec",
)


def _post_action(payload: dict) -> dict:
    if not WEBHOOK_URL or "PASTE_YOUR_WEB_APP_URL_HERE" in WEBHOOK_URL:
        raise ValueError("Set WEBHOOK_URL in sync_to_sheet.py or $env:SHEET_WEBHOOK_URL first.")
    resp = requests.post(WEBHOOK_URL, json=payload, timeout=35)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and data.get("ok") is False:
        raise RuntimeError(data.get("error") or "Apps Script returned an error.")
    return data


def sync_results_to_sheet(results: list, store: str = "amazon.in") -> dict:
    data = _post_action({"action": "sync_prices", "store": store, "results": results})
    print("Google Sheet sync response:", json.dumps(data, indent=2))
    return data


def add_book_to_sheet(title: str, author: str = "", isbn: str = "", publisher: str = "") -> dict:
    return _post_action({
        "action": "add_book",
        "title": title,
        "author": author,
        "isbn": isbn,
        "publisher": publisher,
    })


def add_store_to_sheet(
    name: str,
    website: str = "",
    country: str = "Sri Lanka",
    contact_person: str = "",
    whatsapp: str = "",
    email: str = "",
) -> dict:
    return _post_action({
        "action": "add_store",
        "name": name,
        "website": website,
        "country": country,
        "contact_person": contact_person,
        "whatsapp": whatsapp,
        "email": email,
    })


def mark_book_bought(row: int, title: str, purchased_from: str = "", bought_price=None) -> dict:
    return _post_action({
        "action": "mark_bought",
        "row": row,
        "title": title,
        "purchased_from": purchased_from,
        "bought_price": bought_price,
    })


if __name__ == "__main__":
    with open("results.json", "r", encoding="utf-8") as f:
        saved_results = json.load(f)
    sync_results_to_sheet(saved_results, store="amazon.in")