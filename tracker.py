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


def parse_price_and_change(text: str, label_pattern: str) -> tuple[float | None, float | None]:
    """
    Tries to grab the price and day-over-day change near a karat/silver label.
    Example text: "24K Gold /g ₹12,737 - 27" or "₹12,737 (-27)"
    """
    match = re.search(
        rf"{label_pattern}.*?₹\s*([\d,]+(?:\.\d+)?)\s*(?:\(\s*)?([+\-−]\s*[\d,]+(?:\.\d+)?)?",
        text,
        re.I | re.S,
    )
    if not match:
        return None, None
    price = float(match.group(1).replace(",", ""))
    raw_change = match.group(2)
    change = None
    if raw_change:
        clean = raw_change.replace("−", "-").replace(" ", "").replace(",", "")
        try:
            change = float(clean)
        except ValueError:
            change = None
    return price, change


def fetch_goodreturns_gold() -> tuple[float, float, float, float | None, float | None, float | None]:
    resp = SESSION.get(GOLD_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text(" ", strip=True)

    # 1. Main price fallback from Goodreturns summary sentence
    m24 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*24\s*karat", text, re.I)
    m22 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*22\s*karat", text, re.I)
    m18 = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram\s*for\s*18\s*karat", text, re.I)

    # 2. Try to read the live change badges (like "24K Gold /g ₹12,737 - 27")
    p24, c24 = parse_price_and_change(text, r"24K\s*Gold\s*/\s*g")
    p22, c22 = parse_price_and_change(text, r"22K\s*Gold\s*/\s*g")
    p18, c18 = parse_price_and_change(text, r"18K\s*Gold\s*/\s*g")

    g24 = p24 if p24 else (float(m24.group(1).replace(",", "")) if m24 else None)
    g22 = p22 if p22 else (float(m22.group(1).replace(",", "")) if m22 else None)
    g18 = p18 if p18 else (float(m18.group(1).replace(",", "")) if m18 else (round(g24 * (18 / 24)) if g24 else None))

    if not (g24 and g22):
        raise ValueError("Could not parse 24K/22K gold prices from Goodreturns Chennai page.")

    return g24, g22, g18, c24, c22, c18


def fetch_goodreturns_silver() -> tuple[float, float | None]:
    resp = SESSION.get(SILVER_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text(" ", strip=True)

    ps, cs = parse_price_and_change(text, r"Silver\s*/\s*g")
    if ps:
        return ps, cs

    ms = re.search(r"₹\s*([\d,]+(?:\.\d+)?)\s*per\s*gram", text, re.I)
    if not ms:
        raise ValueError("Could not parse silver price from Goodreturns Chennai page.")
    return float(ms.group(1).replace(",", "")), None


def get_previous_rates() -> dict | None:
    if not os.path.exists(HISTORY_FILE):
        return None
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-1] if rows else None


def save_rates(date_str: str, g24: float, g22: float, g18: float, silver: float) -> None:
    file_exists = os.path.exists(HISTORY_FILE) and os.path.getsize(HISTORY_FILE) > 0
    with open(HISTORY_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["date", "gold_24k_1g", "gold_22k_1g", "gold_18k_1g", "silver_1g"])
        writer.writerow([date_str, g24, g22, g18, silver])


def format_diff(current: float, live_change: float | None, previous_str: str | None) -> str:
    # Prefer live change from Goodreturns; otherwise compare with rates_history.csv
    if live_change is not None:
        diff = live_change
    elif previous_str:
        diff = current - float(previous_str)
    else:
        return ""

    if abs(diff) < 0.01:
        return "  (➖ 0)"
    if diff > 0:
        return f"  (+{diff:,.0f} 🔺)"
    return f"  (-{abs(diff):,.0f} 🔻)"


def send_telegram(
    date_str: str,
    g24: float,
    g22: float,
    g18: float,
    silver: float,
    c24: float | None,
    c22: float | None,
    c18: float | None,
    cs: float | None,
    prev: dict | None,
) -> None:
    g24_diff = format_diff(g24, c24, prev.get("gold_24k_1g") if prev else None)
    g22_diff = format_diff(g22, c22, prev.get("gold_22k_1g") if prev else None)
    g18_diff = format_diff(g18, c18, prev.get("gold_18k_1g") if prev else None)
    s_diff = format_diff(silver, cs, prev.get("silver_1g") if prev else None)

    text = (
        f"🪙 <b>Chennai Gold &amp; Silver Rates</b>\n"
        f"📅 <b>Date:</b> {date_str}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🥇 <b>24K Gold (1g):</b> ₹{g24:,.0f}{g24_diff}\n"
        f"🥇 <b>24K Gold (10g):</b> ₹{g24 * 10:,.0f}\n\n"
        f"✨ <b>22K Gold (1g):</b> ₹{g22:,.0f}{g22_diff}\n"
        f"✨ <b>22K Gold (8g / 1 sovereign):</b> ₹{g22 * 8:,.0f}\n\n"
        f"🔸 <b>18K Gold (1g):</b> ₹{g18:,.0f}{g18_diff}\n\n"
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
    g24, g22, g18, c24, c22, c18 = fetch_goodreturns_gold()
    silver, cs = fetch_goodreturns_silver()

    send_telegram(date_str, g24, g22, g18, silver, c24, c22, c18, cs, prev)
    save_rates(date_str, g24, g22, g18, silver)
    print(f"Sent Chennai rates for {date_str}: 24K={g24} ({c24}), 22K={g22} ({c22}), 18K={g18} ({c18}), Silver={silver} ({cs})")


if __name__ == "__main__":
    main()
