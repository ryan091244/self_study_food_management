import hashlib
import os
import unittest
from unittest.mock import patch

import mongomock
import food_backend as backend


class PantryTest(unittest.TestCase):
    def test_inventory(self):
        client = backend.app.test_client()
        with patch.dict(os.environ, FOOD_PASSWORD_SHA256=hashlib.sha256(b"demo").hexdigest(), RENDER=""), patch.object(backend, "db", None):
            self.assertEqual(client.get("/uptime").status_code, 200)
            self.assertEqual(client.get("/").status_code, 401)
            auth = dict(auth=("food", "demo"))
            self.assertEqual(client.get("/", **auth).status_code, 503)
            backend.db = mongomock.MongoClient().management.food
            data = dict(name="梨", amount="2", exp_date="2025-01-01", remarks="")
            self.assertEqual(client.post("/upload", data=data, **auth).status_code, 403)
            self.assertEqual(client.post("/upload", data=data, headers={"Origin":"http://localhost"}, **auth).status_code, 302)
            self.assertIn("已過期", client.get("/", **auth).text)
            row = client.post("/api/food", json=data, **auth).json
            path = "/api/food/" + row["id"]
            self.assertEqual(client.get("/edit/" + row["id"], **auth).status_code, 200)
            self.assertEqual(client.put(path, json=dict(data, amount="3"), **auth).json["amount"], "3")
            self.assertEqual(client.delete(path, json={}, **auth).status_code, 400)
            self.assertEqual(client.delete(path, json={"confirm": True}, **auth).status_code, 200)
            self.assertEqual(len(client.get("/api/food", **auth).json["items"]), 1)
