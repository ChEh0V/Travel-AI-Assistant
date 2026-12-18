import unittest,os
from unittest.mock import patch
from server import ticket_answer,generate

class LocalChecks(unittest.TestCase):
    def test_louvre(self):
        r=ticket_answer("Сколько стоит вход в Лувр?",{})
        for price in ("22 €","32 €"):
            self.assertIn(price,r["reply"])
        self.assertIn("louvre.fr",r["sources"][0]["url"])
        self.assertIsNone(ticket_answer("Где вход в Лувр?",{}))

    def test_hippo(self):
        with patch.dict("server.PROVIDERS",{"lisbon-9":lambda day,n:(["11:00"],dict(people=n,currency="EUR",total=n*30))}):
            r=ticket_answer("Покажи рейсы HIPPOtrip на завтра на двоих",{})
            self.assertIn("11:00",r["reply"])
            self.assertIn("60 €",r["reply"])

    def test_no_invented_times(self):
        def offline(*args):
            raise TimeoutError()
        with patch.dict("server.PROVIDERS",{"lisbon-9":offline}):
            r=ticket_answer("Покажи рейсы HIPPOtrip на завтра на двоих",{})
            self.assertIn("Не удалось",r["reply"])
            self.assertNotIn("€",r["reply"])

    def test_selection_validation(self):
        base=dict(status="answered",reply="Город — Факт. Детали. [G1]",required={"G1":["Факт"]},sources=[{"id":"G1"}])
        with patch.dict(os.environ,RAG_MODEL="test"):
            for value in ['{"G1":1}','{"G1":"1"}','{"G1":{"1":1}}']:
                with patch("server.request_completion",return_value=value):
                    self.assertEqual(generate(base,"Вопрос")["mode"],"llm-extractive")
            for value in ['{"G1":5}','{"G1":-1}','{"G1":{"1":0}}','{"G1":true}','{"G2":0}','{"G1":"чужой текст"}']:
                with patch("server.request_completion",return_value=value):
                    self.assertEqual(generate(base,"Вопрос")["mode"],"extractive-fallback")
