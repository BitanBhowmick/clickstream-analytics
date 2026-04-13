"""
generate_data.py
----------------
Generates realistic fake clickstream logs (login, logout, page views, errors)
and saves them as JSON Lines files — one file per day — to ./data/

Run:
    python scripts/generate_data.py

Output files:  data/clickstream_YYYY-MM-DD.jsonl   (7 days of data)
"""

import json
import random
import os
from datetime import datetime, timedelta

# ──────────────────────────────────────────────
# CONFIG
# ──────────────────────────────────────────────
NUM_USERS   = 40          # distinct user pool
DAYS        = 7           # days of history to generate
SEED        = 42
random.seed(SEED)

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ──────────────────────────────────────────────
# FAKE USER POOL
# ──────────────────────────────────────────────
USERS = [f"user_{str(i).zfill(3)}" for i in range(1, NUM_USERS + 1)]

PAGES = [
    "/dashboard", "/products", "/cart", "/checkout",
    "/profile", "/orders", "/search", "/settings",
    "/help",     "/promotions",
]

ERROR_PAGES = ["/checkout", "/cart", "/orders"]

DEVICES   = ["mobile", "desktop", "tablet"]
BROWSERS  = ["Chrome", "Safari", "Firefox", "Edge"]
COUNTRIES = ["IN", "US", "GB", "SG", "AU", "DE", "CA"]

# Weighted hour distribution — peaks at morning & evening (IST)
HOUR_WEIGHTS = [
    0.5, 0.3, 0.2, 0.2, 0.3, 0.5,   # 0–5
    1.5, 3.0, 5.0, 4.0, 3.5, 3.0,   # 6–11
    3.5, 3.0, 3.0, 3.5, 4.0, 5.5,   # 12–17
    6.0, 5.0, 4.0, 3.0, 2.0, 1.0,   # 18–23
]

def weighted_hour():
    hours = list(range(24))
    return random.choices(hours, weights=HOUR_WEIGHTS, k=1)[0]

def random_ts(date: datetime, hour: int) -> str:
    minute = random.randint(0, 59)
    second = random.randint(0, 59)
    return date.replace(hour=hour, minute=minute, second=second).isoformat() + "Z"

# ──────────────────────────────────────────────
# EVENT GENERATORS
# ──────────────────────────────────────────────
def make_login(user_id, ts, session_id, device, browser, country):
    return {
        "event_type":  "login",
        "user_id":     user_id,
        "session_id":  session_id,
        "timestamp":   ts,
        "device":      device,
        "browser":     browser,
        "country":     country,
        "status":      random.choices(["success", "failed"], weights=[92, 8])[0],
    }

def make_page_view(user_id, ts, session_id, page, device):
    return {
        "event_type":    "page_view",
        "user_id":       user_id,
        "session_id":    session_id,
        "timestamp":     ts,
        "page":          page,
        "device":        device,
        "duration_sec":  random.randint(5, 300),
        "scroll_depth":  round(random.uniform(0.1, 1.0), 2),
    }

def make_error(user_id, ts, session_id, page, device):
    error_codes = [400, 403, 404, 500, 502, 503]
    return {
        "event_type":  "error",
        "user_id":     user_id,
        "session_id":  session_id,
        "timestamp":   ts,
        "page":        page,
        "device":      device,
        "error_code":  random.choice(error_codes),
        "error_msg":   random.choice([
            "Payment gateway timeout",
            "Session expired",
            "Item out of stock",
            "Internal server error",
            "Rate limit exceeded",
        ]),
    }

def make_logout(user_id, ts, session_id, device):
    return {
        "event_type":  "logout",
        "user_id":     user_id,
        "session_id":  session_id,
        "timestamp":   ts,
        "device":      device,
        "reason":      random.choices(
            ["user_initiated", "session_timeout", "inactivity"],
            weights=[60, 25, 15]
        )[0],
    }

# ──────────────────────────────────────────────
# MAIN GENERATION LOOP
# ──────────────────────────────────────────────
base_date = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

for day_offset in range(DAYS):
    day = base_date - timedelta(days=DAYS - day_offset - 1)
    events = []
    session_counter = 1000 * day_offset  # unique across days

    # How many sessions today? Weekend dip included
    is_weekend = day.weekday() >= 5
    num_sessions = random.randint(30 if is_weekend else 60, 50 if is_weekend else 100)

    for _ in range(num_sessions):
        user_id    = random.choice(USERS)
        session_id = f"sess_{session_counter:06d}"
        session_counter += 1

        device  = random.choice(DEVICES)
        browser = random.choice(BROWSERS)
        country = random.choice(COUNTRIES)

        login_hour = weighted_hour()
        login_ts   = random_ts(day, login_hour)

        # ── Login event
        login_ev = make_login(user_id, login_ts, session_id, device, browser, country)
        events.append(login_ev)

        if login_ev["status"] == "failed":
            continue  # no further activity after failed login

        # ── Page views (2–12 pages per session)
        num_pages   = random.randint(2, 12)
        current_min = datetime.fromisoformat(login_ts[:-1]).replace(tzinfo=None).minute

        for p in range(num_pages):
            page = random.choice(PAGES)
            offset_min = (p + 1) * random.randint(1, 8)
            view_minute = (current_min + offset_min) % 60
            add_hour    = (current_min + offset_min) // 60
            view_hour   = min(login_hour + add_hour, 23)
            view_ts     = random_ts(day, view_hour)

            events.append(make_page_view(user_id, view_ts, session_id, page, device))

            # 7% chance of error on risky pages
            if page in ERROR_PAGES and random.random() < 0.07:
                events.append(make_error(user_id, view_ts, session_id, page, device))

        # ── Logout event
        session_len_min = random.randint(5, 90)
        logout_hour = min(login_hour + session_len_min // 60, 23)
        logout_ts   = random_ts(day, logout_hour)
        events.append(make_logout(user_id, logout_ts, session_id, device))

    # Sort by timestamp and write to file
    events.sort(key=lambda e: e["timestamp"])
    filename = os.path.join(OUTPUT_DIR, f"clickstream_{day.strftime('%Y-%m-%d')}.jsonl")

    with open(filename, "w") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")

    print(f"  {filename}  ({len(events)} events)")

print(f"\nDone — generated {DAYS} files in {OUTPUT_DIR}/")
