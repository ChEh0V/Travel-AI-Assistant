"""Route entities and dated, source-backed recommendations."""
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from freshness import RULES, visit
from search import CUISINE_STEMS, tokens

STOPS = json.loads(Path(__file__).with_name("stops.json").read_bytes())
BY_ID = {stop["id"]: stop for stop in STOPS}
CITIES = {"vienna": "Vienna", "paris": "Paris", "rome": "Rome",
          "barcelona": "Madrid", "prague": "Prague", "lisbon": "Lisbon"}
WEEK = ("понедельник", "вторник", "сред", "четверг", "пятниц", "суббот", "воскресен")
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
FOOD = re.compile(r"поесть|перекус|пообед|поужин|позавтрак|кафе|кофе|ресторан|пицц")
NEAR = re.compile(r"рядом|близко|неподал[её]ку|поблизости|около|возле|там")
SIGHTS = re.compile(r"что (?:стоит |можно )?(?:посмотреть|посетить|увидеть)|куда сходить|достопримечательност|покажи места")
HOURS = re.compile(r"открыт|закрыт|режим работы|час[ыаов]|расписани|работает|посетить|пускают|когда можно")
ACCESS_NOTES = {
    "walk": "У прогулочного маршрута нет общего расписания. У заведений свой режим работы.",
    "exterior": "Остановка рассчитана на осмотр с улицы. Для входа в здание проверьте сайт.",
    "departure": "Время отправления и свободные места проверьте у оператора на выбранную дату.",
    "grounds": "Точные часы доступа на территорию на эту дату не подтверждены.",
}


def forms(row):
    return [" " + " ".join(tokens(name)) + " " for name in [row["name"], *row["aliases"]]]


NAMES = {row["id"]: forms(row) for row in STOPS}


def mentioned(text, city):
    phrase = " " + " ".join(tokens(text)) + " "
    return [row for row in STOPS if (not city or row["city"] == city)
            and any(name in phrase for name in NAMES[row["id"]])]


def local_today(now, city):
    try:
        return now.astimezone(ZoneInfo("Europe/" + CITIES[city])).date()
    except ZoneInfoNotFoundError:
        # Windows without tzdata. All six cities follow the EU transition at 01:00 UTC.
        utc = now.astimezone(timezone.utc)
        def boundary(month):
            last = datetime(utc.year, month, 31, 1, tzinfo=timezone.utc)
            return last - timedelta(days=(last.weekday() + 1) % 7)
        offset = int(city != "lisbon") + int(boundary(3) <= utc < boundary(10))
        return (utc + timedelta(hours=offset)).date()


def requested_date(text, today, trip, previous=None):
    iso = re.search(r"\b\d{4}-\d\d-\d\d\b", text)
    if iso:
        return date.fromisoformat(iso[0])
    numeric = re.search(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?\b", text)
    named = re.search(r"\b(\d{1,2}) (" + "|".join(MONTHS) + r")(?: (\d{4}))?\b", text)
    if numeric or named:
        day, month, year = (numeric or named).groups()
        month = int(month) if numeric else MONTHS.index(month) + 1
        if not year and trip and isinstance(trip, dict) and trip.get("start") and trip.get("end"):
            start, end = (date.fromisoformat(trip[k]) for k in ("start", "end"))
            for candidate in (start.year, end.year):
                try:
                    visit_day = date(candidate, month, int(day))
                except ValueError:
                    continue
                if start <= visit_day <= end:
                    return visit_day
        return date(int(year or today.year), month, int(day))
    for word, delta in (("послезавтра", 2), ("завтра", 1), ("сегодня", 0), ("вчера", -1)):
        if word in text:
            return today + timedelta(days=delta)
    for weekday, stem in enumerate(WEEK):
        if re.search(r"(?<!\w)" + stem + r"[а-яё]*\b", text):
            return today + timedelta(days=(weekday - today.weekday()) % 7)
    if previous:
        return requested_date(previous, today, trip)
    if trip:
        start, end = (date.fromisoformat(trip[k]) for k in ("start", "end"))
        if end < start:
            raise ValueError("Invalid date range")
        return max(today, start) if today <= end else start
    return today


def attraction(row, day, now, checks, rules):
    key = row["id"]
    rule = rules.get(key)
    status = visit(rule, day, now, checks)
    summary = row["summary"]
    if row["checked_at"] and now - datetime.fromisoformat(row["checked_at"]) > timedelta(days=365):
        row = dict(row, coordinates=None)
    sources = []
    if rule:
        sources.append(dict(id="hours-" + key, title=row["name"] + " · расписание",
                            url=rule["url"], checked_at=status["checked_at"] or rule["checked_at"]))
    if not rule and row.get("official_url"):
        sources.append(dict(id="site-" + key, title=row["name"], url=row["official_url"],
                            checked_at=row.get("official_checked_at")))
    if row["url"]:
        sources.append(dict(id="geo-" + key, title=row["name"], url=row["url"], checked_at=row["checked_at"]))
    if status["status"] == "open":
        summary += " Часы работы " + status["hours"] + "."
        if "last_entry" in status:
            summary += " Последний вход в " + status["last_entry"] + "."
        if rule.get("entry"):
            summary += " " + rule["entry"]
    elif status["status"] == "closed":
        summary += " В этот день закрыто."
    elif status.get("window"):
        summary += " " + status["window"]
    elif row["access"] in ACCESS_NOTES:
        summary += " " + ACCESS_NOTES[row["access"]]
    else:
        summary += " Расписание на эту дату не подтверждено."
    lat, lon = row["coordinates"] or (None, None)
    return dict(id=key, city=row["city"], kind="attraction", name=row["name"], summary=summary,
                address=row.get("address"),
                lat=lat, lon=lon, official_url=row["official_url"], ticket_url=row["ticket_url"],
                visit=status, sources=sources)


def distance(a, b):
    lat, lon = map(math.radians, a)
    other_lat, other_lon = map(math.radians, b)
    h = math.sin((lat-other_lat)/2)**2 + math.cos(lat)*math.cos(other_lat)*math.sin((lon-other_lon)/2)**2
    return round(12_742_000 * math.asin(math.sqrt(min(1, h))))


def nearby(index, anchor, text, day, now):
    if not anchor["coordinates"] or now - datetime.fromisoformat(anchor["checked_at"]) > timedelta(days=365):
        return []
    category = "cafe" if re.search("кафе|кофе", text) else "restaurant" if "ресторан" in text else None
    tags = {**CUISINE_STEMS, "пицц": "pizza", "австрийск": "austrian", "азиатск": "asian"}
    wanted = {tag for stem, tag in tags.items() if stem in text}
    candidates = []
    for item in index.venues.values():
        if item["code"] != anchor["city"] or item["category"] not in ("restaurant", "cafe"):
            continue
        on_site = item.get("complex_id") == anchor["id"]
        if (category and item["category"] != category) or (not on_site and not item.get("coordinates")):
            continue
        if (now.date() - date.fromisoformat(item["checked"][:10])).days > 180:
            continue
        if wanted and not wanted.intersection(item.get("cuisine", "").split(";")):
            continue
        metres = -1 if on_site else distance(anchor["coordinates"], item["coordinates"])
        if metres <= 2500:
            candidates.append((metres, item["id"], item))
    cards = []
    seen = set()
    for metres, key, item in sorted(candidates):
        name = item["name"]
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        lat, lon = item.get("coordinates") or (None, None)
        sources = [dict(id=key, title=name, url=item["url"], checked_at=item.get("checked"))]
        if item.get("geo_url"):
            sources.append(dict(id="geo-" + key, title=name, url=item["geo_url"], checked_at=item["geo_checked"]))
        label = "Кафе" if item["category"] == "cafe" else "Ресторан"
        cards.append(dict(id=key, city=anchor["city"], name=name, kind="restaurant",
                          summary=f"{label} на территории фонда Галуста Гюльбенкяна." if metres < 0 else f"{label}, {metres} м по прямой от точки «{anchor['name']}».",
                          distance_m=None if metres < 0 else metres, lat=lat, lon=lon, address=item.get("address") or None,
                          official_url=item["url"] if item.get("credit", "").startswith("Официальный") else None,
                          ticket_url=None, sources=sources, visit=visit(None, day, None, {})))
    return cards


def gap(message):
    return dict(status="insufficient", mode="extractive", reply=message, sources=[], hits=[])


def recommend(index, messages, city="", trip=None, *, now=None, checks=None, rules=RULES):
    text = messages[-1]["content"].casefold()
    if len(messages) >= 3 and messages[-2].get("role") == "assistant" and messages[-2]["content"].startswith(("Какой из упомянутых", "Какое место")):
        if mentioned(text, city):
            text = re.sub(r"^.*?(?=рядом|поесть|открыт|закрыт)", "", messages[-3]["content"].casefold()) + " " + text
    food = FOOD.search(text) and NEAR.search(text)
    sights = SIGHTS.search(text)
    if not (food or sights or HOURS.search(text) or re.search(r"вход|завтра|сегодня|послезавтра", text)):
        return None
    if re.search(r"выставк|концерт|афиш|мероприят|отел[ьяе]|рейс|поезд[аы]", text):
        return None
    cities = {index.guides[k]["code"] for k in index.guide_ids(text)}
    if len(cities) > 1:
        return gap("Уточните город для поиска.")
    if cities:
        city = next(iter(cities))
    if city and city not in CITIES:
        return None
    if "пикассо" in text and city != "barcelona":
        return None if city else gap("Уточните город музея Пикассо.")
    matches = mentioned(text, city)
    previous = None
    if not matches and (food or re.search(r"\bтам\b|\bон[аои]?\b", text)):
        for message in reversed(messages[:-1]):
            matches = mentioned(message["content"], city)
            if matches:
                previous = next((m["content"].casefold() for m in reversed(messages[:-1])
                                 if m.get("role") == "user"), None)
                break
            prior_codes = {index.guides[k]["code"] for k in index.guide_ids(message["content"])}
            if prior_codes and (not city or city not in prior_codes):
                break
        if not matches:
            return gap("Какое место вы имеете в виду?")
    if len(matches) > 1 and (food or not sights or len({s["city"] for s in matches}) > 1):
        return gap("Какой из упомянутых объектов вы имеете в виду?")
    if matches:
        city = matches[0]["city"]
    if not city or (not matches and not sights):
        return None
    if not matches and (re.search(r'«|"|в музе[ея]|внутри|на выставке', text) or mentioned(text, "")):
        return gap("Уточните название места в выбранном городе.")
    now = now or datetime.now(timezone.utc)
    try:
        day = requested_date(text, local_today(now, city), trip, previous)
    except (ValueError, KeyError, TypeError):
        return gap("Уточните дату посещения.")
    if food:
        cards = nearby(index, matches[0], text, day, now)
        if not cards:
            return gap("Поблизости нет подтверждённых вариантов с такими условиями.")
    else:
        rows = matches or [BY_ID[key] for key in rules if BY_ID[key]["city"] == city]
        if not matches:
            rows.sort(key=lambda s: rules[s["id"]]["week"].count(None))
        if not matches and re.search(r"три|несколько|подборк|топ", text):
            rows.extend(s for s in STOPS if s["city"] == city and s["id"] not in rules and s["coordinates"])
        cards = [attraction(s, day, now, checks or {}, rules) for s in rows if s["url"] or s["official_url"]]
        if not cards:
            return gap("Нет проверенного источника для этого места.")
        if not matches:
            cards.sort(key=lambda c: (c["visit"]["status"] == "closed", c["id"] not in rules,
                                      c["visit"]["status"] == "unknown"))
    hits = [c["sources"][0]["id"] for c in cards[:5]]
    limit = 3 if food or matches or re.search(r"три|несколько|подборк|топ", text) else 1
    cards = cards[:limit]
    reply = "\n".join(f"{c['name']} — {c['summary']} [{c['sources'][0]['id']}]" for c in cards)
    return dict(status="answered", mode="extractive", reply=reply, hits=hits,
                sources=[s for c in cards for s in c["sources"]], places=cards)
