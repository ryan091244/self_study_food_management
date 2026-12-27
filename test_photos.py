import io
import hashlib
import os
import unittest
from unittest.mock import patch

import mongomock
from PIL import Image
import food_backend as backend


class PhotoTests(unittest.TestCase):
    def setUp(self):
        self.client = backend.app.test_client()
        self.db = mongomock.MongoClient().management.food
        self.auth = dict(auth=("food", "demo"))
        self.web = dict(**self.auth, headers={"Origin": "http://localhost"})
        self.data = dict(name="梨", amount="1", exp_date="2027-05-01")
        for context in [
            patch.object(backend, "db", self.db),
            patch.dict(os.environ, FOOD_PASSWORD_SHA256=hashlib.sha256(b"demo").hexdigest(),
                       CLOUDINARY_CLOUD_NAME="demo", CLOUDINARY_API_KEY="key",
                       CLOUDINARY_API_SECRET="secret", RENDER=""),
        ]:
            context.start()
            self.addCleanup(context.stop)
        sdk = patch("photos.cloudinary.uploader")
        self.sdk = sdk.start()
        self.addCleanup(sdk.stop)
        self.sdk.upload.side_effect = lambda raw, public_id, **kw: {
            "secure_url": "https://res.cloudinary.com/demo/" + public_id, "public_id": public_id}
        self.sdk.destroy.return_value = {"result": "ok"}

    def photo(self, path="/upload"):
        buffer = io.BytesIO()
        Image.new("RGB", (2400, 1200), "green").save(buffer, "JPEG")
        buffer.seek(0)
        return self.client.post(path, data=dict(self.data, food_img=(buffer, "fruit.jpg")), **self.web)

    def test_compress_replace_delete(self):
        self.assertEqual(self.photo().status_code, 302)
        with Image.open(io.BytesIO(self.sdk.upload.call_args.args[0])) as image:
            self.assertEqual((image.format, image.size), ("WEBP", (1600, 800)))
        first = self.db.find_one()
        key = str(first["_id"])
        self.assertEqual(self.photo("/update/" + key).status_code, 302)
        self.assertEqual(self.sdk.destroy.call_args.args[0], first["cloudinary_id"])
        second = self.db.find_one()
        self.assertNotEqual(first["cloudinary_id"], second["cloudinary_id"])
        self.assertEqual(self.client.post("/delete/" + key, **self.web).status_code, 302)
        self.assertEqual(self.sdk.destroy.call_args.args[0], second["cloudinary_id"])
        self.assertTrue(self.sdk.destroy.call_args.kwargs["invalidate"])
        self.assertIsNone(self.db.find_one())

    def test_api_retry(self):
        self.photo()
        path = "/api/food/" + str(self.db.find_one()["_id"])
        self.sdk.destroy.side_effect = [TimeoutError(), {"result": "not found"}]
        for status in [502, 200]:
            response = self.client.delete(path, json={"confirm": True}, **self.auth)
            self.assertEqual(response.status_code, status)
            self.assertEqual(self.db.find_one() is None, status == 200)

    def test_missing_config_and_invalid_image(self):
        invalid = dict(self.data, food_img=(io.BytesIO(b"fake"), "fake.jpg"))
        self.assertEqual(self.client.post("/upload", data=invalid, **self.web).status_code, 400)
        os.environ["CLOUDINARY_API_SECRET"] = ""
        self.assertEqual(self.photo().status_code, 503)
        self.assertIsNone(self.db.find_one())
        self.sdk.upload.assert_not_called()

    def test_old_photo_cleanup_retry(self):
        self.photo()
        key = str(self.db.find_one()["_id"])
        self.sdk.destroy.side_effect = [TimeoutError(), {"result": "ok"}]
        self.assertEqual(self.photo("/update/" + key).status_code, 502)
        self.assertTrue(self.db.find_one()["pending_photos"])
        self.client.post("/update/" + key, data=self.data, **self.web)
        self.assertFalse(self.db.find_one()["pending_photos"])
