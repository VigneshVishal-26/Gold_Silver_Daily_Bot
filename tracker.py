import csv
from datetime import datetime, timedelta, timezone
import os
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
HISTORY_FILE = "rates_history.csv"
IST = timezone(timedelta(hours=5, minutes=30))
TROY_OUNCE_TO_GRAMS = 31.1034768


def make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    return session


SESSION = make_session()


def get_yahoo_price(symbol: str) -> float:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = SESSION.get(url, headers=headers, params={"interval": "1d", "range": "1d"}, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    return float(data["chart"]["result"][0]["meta"]["regularMarketPrice"])


def fetch_rates() -> tuple[float, float, float]:
    gold_usd_oz = get_yahoo_price("GC=F")
    silver_usd_oz = get_yahoo_price("SI=F")
    usd_inr = get_yahoo_price("INR=X")

    gold_24k_1g = (gold_usd_oz * usd_inr) / TROY_OUNCE_TO_GRAMS
    gold_22k_1g = gold_24k_1g * (22 / 24)
    silver_1g = (silver_usd_oz * usd_inr) / TROY_OUNCE_TO_GRAMS
    return round(gold_24k_1g, 2), round(gold_22k_1g, 2), round(silver_1g, 2)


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
    return f" ({arrow} ₹{abs(diff):,.2f})"


def send_telegram(date_str: str, g24: float, g22: float, silver: float, prev: dict | None) -> None:
    g24_diff = format_diff(g24, prev["gold_24k_1g"] if prev else None)
    g22_diff = format_diff(g22, prev["gold_22k_1g"] if prev else None)
    s_diff = format_diff(silver, prev["silver_1g"] if prev else None)

    text = (
        f"🪙 <b>Daily Gold &amp; Silver Rates</b>\n"
        f"📅 <b>Date:</b> {date_str}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🥇 <b>24K Gold (1g):</b> ₹{g24:,.2f}{g24_diff}\n"
        f"🥇 <b>24K Gold (10g):</b> ₹{g24 * 10:,.0f}\n\n"
        f"✨ <b>22K Gold (1g):</b> ₹{g22:,.2f}{g22_diff}\n"
        f"✨ <b>22K Gold (8g / 1 sovereign):</b> ₹{g22 * 8:,.0f}\n\n"
        f"🥈 <b>Silver (1g):</b> ₹{silver:,.2f}{s_diff}\n"
        f"🥈 <b>Silver (1kg):</b> ₹{silver * 1000:,.0f}\n\n"
        f"<i>Indicative spot rates (excl. import duty, 3% GST &amp; making charges).</i>"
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
    g24, g22, silver = fetch_rates()

    send_telegram(date_str, g24, g22, silver, prev)
    save_rates(date_str, g24, g22, silver)
    print(f"Sent daily rates for {date_str}: 24K={g24}, 22K={g22}, Silver={silver}")


if __name__ == "__main__":
    main()
