import json
import os
import requests

WEBHOOK_URL = os.environ.get("SHEET_WEBHOOK_URL", "https://script.google.com/macros/s/AKfycbxpUN4wonvVAtw2go3RzRASExoW8afBKLN4nhBp6b3_5Uitf5q_-CdLMxYm-rJMa7tryg/exec")


def sync_results_to_sheet(results: list, store: str = "amazon.in") -> None:
    if not WEBHOOK_URL or "PASTE_YOUR_WEB_APP_URL_HERE" in WEBHOOK_URL:
        raise ValueError("Set WEBHOOK_URL in sync_to_sheet.py or $env:SHEET_WEBHOOK_URL first.")

    payload = {
        "store": store,
        "results": results,
    }
    resp = requests.post(WEBHOOK_URL, json=payload, timeout=30)
    resp.raise_for_status()
    print("Google Sheet sync response:", json.dumps(resp.json(), indent=2))


if __name__ == "__main__":
    with open("results.json", "r", encoding="utf-8") as f:
        saved_results = json.load(f)
    sync_results_to_sheet(saved_results, store="amazon.in")