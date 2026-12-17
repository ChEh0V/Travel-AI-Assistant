"""Only an unchanged, reviewed page can renew an opening-hours assertion."""
import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

RULES = json.loads(Path(__file__).with_name("hours.json").read_bytes())


def fingerprint(raw):
    text = raw.decode("utf-8-sig")
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", text, flags=re.I | re.S)
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
    if not text:
        raise ValueError("Empty page")
    return hashlib.sha256(text.encode()).hexdigest()


def download(url):
    request = Request(url, headers={"User-Agent": "TravelAssistant/1.0 (https://github.com/ChEh0V/Travel-AI-Assistant)"})
    with urlopen(request, timeout=8) as response:
        raw = response.read(2_000_001)
        if response.url != url or len(raw) > 2_000_000:
            raise ValueError("Unexpected page")
        return raw


def cached(db):
    db.execute("""CREATE TABLE IF NOT EXISTS schedule_checks (
        url TEXT PRIMARY KEY, digest TEXT, checked TEXT, changed INTEGER)""")
    return {url: (digest, checked, changed) for url, digest, checked, changed
            in db.execute("SELECT url,digest,checked,changed FROM schedule_checks")}


def refresh_hours(db, fetch=download, now=None, rules=RULES):
    previous = cached(db)
    results = {}
    updates = []
    for rule in rules.values():
        url = rule["url"]
        if url in results:
            continue
        stamp = now or datetime.now(timezone.utc)
        old = previous.get(url)
        if old and old[0] == rule["digest"] and timedelta(0) <= stamp - datetime.fromisoformat(old[1]) < timedelta(hours=6):
            results[url] = "cached"
            continue
        for attempt in range(2):
            try:
                digest = fingerprint(fetch(url))
                changed = digest != rule["digest"]
                results[url] = "review" if changed else "verified"
                updates.append((url, rule["digest"], stamp.isoformat(), changed))
                break
            except (OSError, ValueError):
                results[url] = "unavailable"
    with db:
        db.executemany("INSERT OR REPLACE INTO schedule_checks VALUES (?,?,?,?)", updates)
    return results


def visit(rule, day, now, checks):
    result = dict(date=day.isoformat() if day else None, status="unknown", checked_at=None, source_url=None)
    if not rule:
        return result
    checked = rule["checked_at"]
    check = checks.get(rule["url"])
    if check and check[0] == rule["digest"] and check[1] >= checked:
        if check[2]:
            return result
        checked = check[1]
    result.update(checked_at=checked, source_url=rule["url"])
    age = now - datetime.fromisoformat(checked)
    if not day or not timedelta(0) <= age <= timedelta(days=7):
        return result
    if not rule["since"] <= day.isoformat() <= rule["until"]:
        return result
    value = rule["exceptions"].get(day.isoformat(), rule["week"][day.weekday()])
    if value == "closed":
        result["status"] = "closed"
    elif isinstance(value, str) and re.fullmatch(r"\d\d:\d\d–\d\d:\d\d", value):
        start, end = value.split("–")
        if start < end and all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in (start, end)):
            result.update(status="open", hours=value)
            if rule.get("last_entry"):
                minutes = rule.get("last_by_date", {}).get(day.isoformat(), rule["last_entry"])
                limit = datetime.strptime(end, "%H:%M") - timedelta(minutes=minutes)
                result["last_entry"] = limit.strftime("%H:%M")
    return result
