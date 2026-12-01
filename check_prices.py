import asyncio
import json
from browser_use import Agent, Browser, ChatGoogle

INR_TO_LKR = 3.5823

BOOKS_TO_CHECK = [
    {"row": 7, "title": "Subterranean", "author": "James Rollins", "isbn": "9780752883830"},
]

async def fetch_price_for_book(book: dict, site: str = "https://www.amazon.in") -> dict:
    task = (
        f"Go to {site} and search for ISBN '{book['isbn']}' or title '{book['title']}' "
        f"by {book['author']}. Find a single standalone physical book listing "
        f"(strictly IGNORE Kindle eBooks, Audiobooks, Audible, box sets, bundles, or multi-book collections). "
        f"Check the Paperback price first. Also check if a Hardcover / Hardback edition is available "
        f"for the same standalone book—if the Hardcover / Hardback is cheaper than the Paperback "
        f"(or if only Hardcover / Hardback is available in print), select the Hardcover / Hardback price instead; "
        f"otherwise select the Paperback price. "
        f"Return ONLY valid JSON with keys: "
        f"'found' (bool), 'format' ('Paperback' or 'Hardback' or null), 'is_hardback' (bool), "
        f"'price' (number or null), 'currency' (string or null), "
        f"'title_matched' (string or null), 'notes' (string—explicitly mention if Hardback was chosen over Paperback and why)."
    )
    browser = Browser("chromium")
    llm = ChatGoogle(model="gemini-3.5-flash-lite")
    agent = Agent(
        task=task,
        llm=llm,
        browser=browser,
    )
    result = await agent.run(max_steps=15)
    raw_text = result.final_result() or ""

    cleaned = raw_text.strip()
    if "```" in cleaned:
        parts = cleaned.split("```")
        for part in parts:
            part_str = part.replace("json", "", 1).strip()
            if part_str.startswith("{"):
                cleaned = part_str
                break

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = {
            "found": False,
            "format": None,
            "is_hardback": False,
            "price": None,
            "currency": None,
            "title_matched": None,
            "notes": raw_text,
        }

    price = parsed.get("price")
    currency = (parsed.get("currency") or "").upper()
    fmt = parsed.get("format")
    is_hardback = bool(parsed.get("is_hardback")) or (
        isinstance(fmt, str) and fmt.strip().lower() in {"hardback", "hardcover"}
    )

    lkr_price = None
    if isinstance(price, (int, float)) and price > 0:
        if currency == "INR":
            lkr_price = round(price * INR_TO_LKR, 2)
        elif currency == "LKR":
            lkr_price = round(float(price), 2)

    notes = parsed.get("notes", "")
    if is_hardback and "[HARDBACK]" not in notes.upper():
        notes = f"[HARDBACK] {notes}".strip()

    return {
        "row": book["row"],
        "title": book["title"],
        "isbn": book["isbn"],
        "found": parsed.get("found", False),
        "format": "Hardback" if is_hardback else ("Paperback" if fmt else None),
        "is_hardback": is_hardback,
        "raw_price": price,
        "currency": currency,
        "lkr_price": lkr_price,
        "matched_title": parsed.get("title_matched"),
        "notes": notes,
    }


async def main():
    results = []
    for book in BOOKS_TO_CHECK:
        try:
            item = await fetch_price_for_book(book, site="https://www.amazon.in")
        except Exception as exc:
            item = {
                "row": book["row"],
                "title": book["title"],
                "isbn": book["isbn"],
                "found": False,
                "format": None,
                "is_hardback": False,
                "raw_price": None,
                "currency": "",
                "lkr_price": None,
                "matched_title": None,
                "notes": f"Error during run: {exc}",
            }

        results.append(item)
        if item["is_hardback"]:
            print(f"*** HARDBACK SELECTED for '{item['title']}' ***")
        print(json.dumps(item, indent=2))

        with open("results.json", "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)

if __name__ == "__main__":
    asyncio.run(main())