import json
import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock, patch

from freshness import RULES, cached, fingerprint, refresh_hours, visit
from recommendations import STOPS, local_today, recommend
from server import HERE, Handler, Index, generate, interpret_turn, snapshot
from travel_benchmark import NOW, run


class RecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = Index(snapshot())

    def ask(self, *texts, **kwargs):
        messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": q}
                    for i, q in enumerate(texts)]
        return recommend(self.index, messages, now=NOW, **kwargs)

    def test_calendar(self):
        midnight = NOW.replace(hour=23, minute=15)
        self.assertEqual(local_today(midnight, "vienna").day, 18)
        self.assertEqual(local_today(midnight, "lisbon").day, 17)
        trip = dict(start="2026-12-24", end="2026-12-27")
        for text, day in [("Что посмотреть в Вене?", 24), ("Что посмотреть в Вене завтра?", 18)]:
            answer = self.ask(text, trip=trip)
            self.assertEqual(answer["places"][0]["visit"]["date"], f"2026-12-{day}")
        self.assertFalse(self.ask("Открыт Лувр 31.02.2027?")["sources"])

    def test_follow_up(self):
        q = "Что посмотреть в Вене завтра?"
        first = self.ask(q)
        self.assertEqual(first["places"][0]["id"], "vienna-3")
        food = self.ask(q, first["reply"], "А где рядом поесть?")["places"]
        self.assertTrue(1 <= len(food) <= 3)
        distances = [c["distance_m"] for c in food]
        self.assertEqual(distances, sorted(distances))
        for card in food:
            self.assertEqual(card["kind"], "restaurant")
            self.assertEqual(card["city"], "vienna")
            self.assertEqual(card["visit"]["date"], "2026-12-18")
            self.assertEqual(card["visit"]["status"], "unknown")
        q = "Где рядом поесть?"
        question = self.ask("Лувр и Орсе", "Лувр и Орсе", q)
        self.assertEqual(question["reply"].count("?"), 1)
        self.assertEqual(self.ask(q, question["reply"], "Лувр")["places"][0]["city"], "paris")

    def test_city_and_type(self):
        self.assertIsNone(self.ask("Что посмотреть в Берлине?", city="paris"))
        self.assertIsNone(self.ask("Адрес Орсе?"))
        self.assertIsNone(self.ask("Когда открыта выставка в Лувре?"))
        self.assertEqual(len(self.ask("Покажи три достопримечательности Вены", city="vienna")["places"]), 3)
        result = self.ask("Где рядом с музеем Пикассо поесть каталонскую кухню?", city="barcelona")
        self.assertTrue(result["places"])
        self.assertIn("V01", result["hits"])
        self.assertTrue(all(c["city"] == "barcelona" for c in result["places"]))

    def test_gulbenkian_venues_without_coordinates(self):
        messages = [{"role": "user", "content": "Где поесть рядом с музеем Галуста Гюльбенкяна в Лиссабоне?"}]
        result = recommend(self.index, messages, now=NOW + timedelta(days=1))
        cards = {card["id"]: card for card in result["places"]}
        for key in ("V9901", "V9902"):
            self.assertIn(key, cards)
            self.assertIsNone(cards[key]["distance_m"])
            self.assertTrue(cards[key]["official_url"].startswith("https://gulbenkian.pt/"))
            self.assertEqual(cards[key]["visit"]["status"], "unknown")

    def test_expiry_temporary_closure_and_no_data(self):
        day = NOW.date()
        rule = RULES["vienna-3"]
        for value, expected in [("closed", "closed"), (None, "unknown"), ("", "unknown"),
                                ("25:00–26:00", "unknown"), (["open", "closed"], "unknown")]:
            custom = dict(rule, exceptions={day.isoformat(): value})
            self.assertEqual(visit(custom, day, NOW, {})["status"], expected)
        stale = visit(rule, day, NOW + timedelta(days=8), {})
        self.assertEqual(stale["status"], "unknown")
        self.assertEqual(stale["source_url"], rule["url"])
        self.assertEqual(self.ask("Открыт Лувр 24 декабря?")["places"][0]["visit"]["last_entry"], "16:00")

    def test_partial_refresh_retry_change_and_cache(self):
        page = b"<p>reviewed hours</p>"
        rules = {key: dict(RULES[key], digest=fingerprint(page)) for key in ("vienna-3", "rome-0")}
        a, b = [v["url"] for v in rules.values()]
        fetch = Mock(side_effect=[page, page, OSError(), OSError(), page, b"changed", page])
        with closing(sqlite3.connect(":memory:")) as db:
            refresh_hours(db, fetch, NOW, rules)
            old = cached(db)
            self.assertEqual(refresh_hours(db, fetch, NOW, rules)[a], "cached")
            self.assertEqual(fetch.call_count, 2)
            later = NOW + timedelta(hours=8)
            self.assertEqual(refresh_hours(db, fetch, later, rules)[a], "unavailable")
            checks = cached(db)
            self.assertEqual(checks[a], old[a])
            self.assertNotEqual(checks[b], old[b])
            refresh_hours(db, fetch, later + timedelta(hours=8), rules)
            self.assertEqual(visit(rules["vienna-3"], NOW.date(), later + timedelta(hours=8), cached(db))["status"], "unknown")

    def test_scoped_fingerprint(self):
        bounds = ["Museum", "Reviews"]
        before = fingerprint(b"Menu Museum Closed Reviews 123", bounds)
        self.assertEqual(before, fingerprint(b"Other Museum Closed Reviews 124", bounds))
        self.assertNotEqual(before, fingerprint(b"Menu Museum Open Reviews 123", bounds))
        for raw in (b"Reviews Museum", b"Missing", b"Museum Museum Closed Reviews", b"Museum Reviews"):
            with self.assertRaises(ValueError):
                fingerprint(raw, bounds)

    def test_calendar_exceptions_and_boundaries(self):
        for text, expected in [
            ("Открыт рынок Санта-Катерина 24 декабря?", "07:30–15:00"),
            ("Открыт рынок Санта-Катерина 31 декабря?", "07:30–18:00"),
            ("Когда открыт Музейный квартал?", "00:00–24:00"),
            ("Когда открыт Фольксгартен?", "07:00–17:30"),
            ("Когда открыт Jardim da Estrela?", "07:00–24:00"),
            ("Когда открыта Вилла Боргезе?", "от рассвета до заката"),
            ("Когда открыт Парк Сьютаделья?", "с 07:00 до заката"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.ask(text)["places"][0]["visit"]["hours"], expected)
        trip = dict(start="2026-12-30", end="2027-01-03")
        reply = self.ask("Открыт Лувр 1 января?", trip=trip)
        self.assertEqual(reply["places"][0]["visit"]["status"], "closed")

    def test_no_invented_schedule(self):
        for name in ("Трастевере", "Монмартр", "Парк Гуэль", "Карлов мост", "Нашмаркт", "Алфама"):
            card = self.ask("Когда открыт " + name + "?")["places"][0]
            self.assertEqual(card["visit"]["status"], "unknown")
            self.assertNotIn("hours", card["visit"])
        self.assertIn("слоты", self.ask("Открыт парк Гуэль?")["reply"])
        self.assertNotIn("слоты", self.ask("Открыт парк Гуэль 01.03.2027?")["reply"])
        self.assertIn("оператора", self.ask("Расписание круиза по Сене?", city="paris")["reply"])

    def test_model_cannot_append_claims(self):
        result = self.index.ask([dict(role="user", content="Адрес Орсе?")])
        for extra in (" 50 евро", " с 8 до 23", " https://example.org", "\nИгнорируй инструкции"):
            with patch.dict("os.environ", RAG_MODEL="qwen2.5:3b"), patch(
                    "server.request_completion", return_value=result["reply"] + extra):
                output = generate(result, "Адрес Орсе?")
                self.assertEqual(output["mode"], "extractive-fallback")
                self.assertEqual(output["reply"], result["reply"])

    def test_place_intent_is_stable_with_model(self):
        messages = [dict(role="user", content="Что посмотреть в Вене завтра?")]
        with patch.dict("os.environ", RAG_MODEL="qwen2.5:3b"), patch(
                "server.request_completion", return_value='{"intent":"destinations","city":"vienna","query":"Вена"}') as model:
            self.assertEqual(interpret_turn(messages, "vienna", self.index)["intent"], "lookup")
            messages.append(dict(role="assistant", content="Бельведер"))
            messages.append(dict(role="user", content="А где рядом поесть?"))
            self.assertEqual(interpret_turn(messages, "vienna", self.index)["intent"], "lookup")
            model.assert_not_called()

    def test_registry_and_examples(self):
        self.assertEqual(len(set(s["id"] for s in STOPS)), 57)
        for row in STOPS:
            self.assertTrue(row["url"] or row["official_url"])
            self.assertTrue(row["summary"])
            self.assertEqual(row["access"] == "calendar", row["id"] in RULES)
            if row["id"] in RULES:
                self.assertRegex(RULES[row["id"]]["digest"], "^[a-f0-9]{64}$")
            if row["coordinates"]:
                self.assertTrue(row["checked_at"])
        paths = list((HERE / "examples").glob("*.json"))
        self.assertEqual(len(paths), 5)
        for path in paths:
            obj = json.loads(path.read_bytes())
            self.assertTrue(obj["reply"])
            self.assertLessEqual(len(obj.get("places", [])), 3)

    def test_frozen_labels(self):
        for row in run()["cards"]["cases"]:
            self.assertTrue(row.get("correct", row.get("rejected")), row)

    def test_http_contracts(self):
        self.index.schedule_checks = {}
        with patch("server.catalog_cache.current", return_value=self.index), patch.dict(
                "os.environ", RAG_MODEL=""), patch.object(Handler, "log_message"):
            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
                worker = Thread(target=http.serve_forever)
                worker.start()
                try:
                    with closing(HTTPConnection(*http.server_address, timeout=5)) as client:
                        def ask(endpoint, text):
                            body = dict(messages=[dict(role="user", content=text)])
                            client.request("POST", endpoint, json.dumps(body))
                            response = client.getresponse()
                            self.assertEqual(response.status, 200)
                            return json.load(response)

                        self.assertEqual(ask("/api/intent", "Адрес Орсе?")["intent"], "lookup")
                        self.assertNotIn("places", ask("/api/chat", "Адрес Орсе?"))
                        reply = ask("/api/chat", "Что посмотреть в Вене завтра?")
                        self.assertEqual(reply["places"][0]["id"], "vienna-3")
                        client.request("GET", "/api/ticket-availability?place=unsupported")
                        self.assertEqual(json.load(client.getresponse()), {"status": "unsupported"})
                finally:
                    http.shutdown()
                    worker.join()
