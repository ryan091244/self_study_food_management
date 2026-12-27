import base64
import html
import re
import hashlib
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit, parse_qs
import mongomock
import food_backend
from gemini_oauth import BASE, RESOURCE, digest


class RemoteTest(unittest.TestCase):
    def setUp(self):
        for ctx in [patch.dict(os.environ, FOOD_PASSWORD_SHA256=digest("demo")),
                    patch.object(food_backend, "db", mongomock.MongoClient().management.food),
                    patch.dict(food_backend.app.config, TESTING=True)]:
            ctx.start()
            self.addCleanup(ctx.stop)
        self.c = food_backend.app.test_client()

    def test_oauth(self):
        c = self.c
        redirect = "https://oauth-redirect.googleusercontent.com/r/test"
        self.assertEqual(c.post("/mcp").status_code, 401)
        self.assertEqual(c.post("/oauth/register", json={"redirect_uris":["https://example.org"]}).status_code,400)
        client = c.post("/oauth/register", json={"redirect_uris":[redirect]}).json
        auth = (client["client_id"],client["client_secret"])
        verifier = "a"*64
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = dict(client_id=auth[0],response_type="code",redirect_uri=redirect,state="test",
                      code_challenge=challenge,code_challenge_method="S256",resource=RESOURCE,scope="mcp")
        url = "/oauth/authorize?"+urlencode(params)
        page = c.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Referrer-Policy"], "same-origin")
        self.assertNotIn('name="referrer"', page.text)
        for origin in ("null", "https://example.org"):
            self.assertEqual(c.post(url, data={"password": "demo"}, headers={"Origin": origin}).status_code, 403)
        retry = c.post(url, data={"password": "wrong"}, headers={"Origin": BASE})
        self.assertEqual(retry.status_code, 401)
        self.assertEqual(retry.headers["Referrer-Policy"], "same-origin")
        self.assertEqual(c.post(url,data={"password":"demo"}).status_code,403)
        result = c.post(url,data={"password":"demo"},headers={"Origin":BASE})
        self.assertEqual(result.status_code, 200)
        def callback(page):
            url = html.unescape(re.search(r'id="return-google" href="([^"]+)"', page.text)[1])
            self.assertTrue(url.startswith(redirect + "?"))
            self.assertEqual(parse_qs(urlsplit(url).query)["state"], ["test"])
            return url
        self.assertIn('src="/static/return-google.js"', result.text)
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertEqual(result.headers["Referrer-Policy"], "no-referrer")
        code = parse_qs(urlsplit(callback(result)).query)["code"][0]
        data = dict(grant_type="authorization_code",redirect_uri=redirect,code=code,code_verifier=verifier)
        bad_result = c.post(url,data={"password":"demo"},headers={"Origin":BASE})
        bad_code = parse_qs(urlsplit(callback(bad_result)).query)["code"][0]
        bad = dict(data, code=bad_code, code_verifier="b"*64)
        self.assertEqual(c.post("/oauth/token",data=bad,auth=auth).status_code,400)
        tokens = c.post("/oauth/token",data=data,auth=auth).json
        self.assertIn("access_token",tokens)
        self.assertEqual(c.post("/oauth/token",data=data,auth=auth).status_code,400)
        refresh = dict(grant_type="refresh_token",refresh_token=tokens["refresh_token"])
        new = c.post("/oauth/token",data=refresh,auth=auth).json
        headers = {"Authorization":"Bearer "+new["access_token"]}
        def rpc(method, **params):
            return c.post("/mcp",json=dict(jsonrpc="2.0",id=1,method=method,params=params),headers=headers)
        self.assertIn("serverInfo",rpc("initialize").json["result"])
        self.assertEqual(len(rpc("tools/list").json["result"]["tools"]),4)
        self.assertIn("content",rpc("tools/call", name="list_food").json["result"])
        self.assertEqual(c.post("/oauth/revoke",data={"token":tokens["refresh_token"]},auth=auth).status_code,200)
        self.assertEqual(rpc("tools/list").status_code,401)
