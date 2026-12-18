import csv
from datetime import datetime, timedelta, timezone
import os
import re
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
HISTORY_FILE = "rates_history.csv"
IST = timezone(timedelta(hours=5, minutes=30))

GOLD_URL = "https://www.goodreturns.in/gold-rates/chennai.html"
SILVER_URL = "https://www.goodreturns.in/silver-rates/chennai.html"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    return session


SESSION = make_session()


def fetch_goodreturns_gold() -> tuple[float, float, float]:
    resp = SESSION.get(GOLD_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text(" ", strip=True)

    # Matches Goodreturns summary text:
    # "₹12,737 per gram for 24 karat ... ₹11,675 per gram for 22 karat ... ₹9,560 per gram for 18 karat"
    m24 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*24\s*karat", text, re.I)
    m22 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*22\s*karat", text, re.I)
    m18 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*18\s*karat", text, re.I)

    if not (m24 and m22):
        raise ValueError("Could not parse 24K/22K gold prices from Goodreturns Chennai page.")

    g24 = float(m24.group(1).replace(",", ""))
    g22 = float(m22.group(1).replace(",", ""))
    g18 = float(m18.group(1).replace(",", "")) if m18 else round(g24 * (18 / 24))
    return g24, g22, g18


def fetch_goodreturns_silver() -> float:
    resp = SESSION.get(SILVER_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text(" ", strip=True)

    # Matches: "₹165 per gram"
    ms = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram", text, re.I)
    if not ms:
        raise ValueError("Could not parse silver price from Goodreturns Chennai page.")
    return float(ms.group(1).replace(",", ""))


def get_previous_rates() -> dict | None:
    if not os.path.exists(HISTORY_FILE):
        return None
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-1] if rows else None


def save_rates(date_str: str, g24: float, g22: float, silver: float) -> None:
    file_exists = os.path.exists(HISTORY_FILE) and os.path.getsize(HISTORY_FILE) > 0
    with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["date", "gold_24k_1g", "gold_22k_1g", "silver_1g"])
        writer.writerow([date_str, g24, g22, silver])


def format_diff(current: float, previous_str: str | None) -> str:
    if not previous_str:
        return ""
    prev = float(previous_str)
    diff = current - prev
    if abs(diff) < 0.01:
        return " (no change)"
    arrow = "🔺" if diff > 0 else "🔻"
    return f" ({arrow} ₹{abs(diff):,.0f})"


def send_telegram(date_str: str, g24: float, g22: float, g18: float, silver: float, prev: dict | None) -> None:
    g24_diff = format_diff(g24, prev["gold_24k_1g"] if prev else None)
    g22_diff = format_diff(g22, prev["gold_22k_1g"] if prev else None)
    s_diff = format_diff(silver, prev["silver_1g"] if prev else None)

    text = (
        f"🪙 <b>Chennai Gold &amp; Silver Rates</b>\n"
        f"📅 <b>Date:</b> {date_str}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🥇 <b>24K Gold (1g):</b> ₹{g24:,.0f}{g24_diff}\n"
        f"🥇 <b>24K Gold (10g):</b> ₹{g24 * 10:,.0f}\n\n"
        f"✨ <b>22K Gold (1g):</b> ₹{g22:,.0f}{g22_diff}\n"
        f"✨ <b>22K Gold (8g / 1 sovereign):</b> ₹{g22 * 8:,.0f}\n\n"
        f"🔸 <b>18K Gold (1g):</b> ₹{g18:,.0f}\n\n"
        f"🥈 <b>Silver (1g):</b> ₹{silver:,.0f}{s_diff}\n"
        f"🥈 <b>Silver (1kg):</b> ₹{silver * 1000:,.0f}\n\n"
        f"<i>Source: Goodreturns Chennai (excl. 3% GST &amp; making charges).</i>"
    )

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    resp = SESSION.post(
        url,
        json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"},
        timeout=20,
    )
    if not resp.ok:
        print(f"Telegram API error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()


def main() -> None:
    now_ist = datetime.now(IST)
    date_str = now_ist.strftime("%d %b %Y")

    prev = get_previous_rates()
    g24, g22, g18 = fetch_goodreturns_gold()
    silver = fetch_goodreturns_silver()

    send_telegram(date_str, g24, g22, g18, silver, prev)
    save_rates(date_str, g24, g22, silver)
    print(f"Sent Chennai rates for {date_str}: 24K={g24}, 22K={g22}, 18K={g18}, Silver={silver}")


if __name__ == "__main__":
    main()
