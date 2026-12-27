"""OAuth authorization server for Google's remote MCP client."""
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlencode

from flask import Blueprint, abort, render_template, request
from flask import request as flask_request
from itsdangerous import BadData, URLSafeSerializer
from oauthlib.oauth2 import OAuth2Error, RequestValidator, WebApplicationServer

remote = Blueprint("remote", __name__)
BASE = "https://ryan-food-pantry.onrender.com"
RESOURCE = BASE + "/mcp"
GOOGLE = re.compile(r"https://oauth-redirect(?:-sandbox|-test)?\.googleusercontent\.com/[ra]/[A-Za-z0-9._~-]+")
METHODS = ["client_secret_post", "client_secret_basic", "none"]
GRANTS = ["authorization_code", "refresh_token"]


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def serializer():
    return URLSafeSerializer(os.environ["FOOD_PASSWORD_SHA256"], salt="pantry-client-v1")


def client_info(client_id):
    try:
        if not isinstance(client_id, str) or len(client_id) > 8192:
            return None
        return serializer().loads(client_id)
    except BadData:
        return None


def now():
    return datetime.now(timezone.utc)


def records():
    from food_backend import db
    if db is None:
        abort(503)
    return db.database["pantry_oauth"]


def store(kind, token, seconds, **data):
    table = records()
    table.create_index("expires", expireAfterSeconds=0)
    key = kind + ":" + digest(token)
    table.replace_one({"_id": key}, dict(data, expires=now()+timedelta(seconds=seconds)), upsert=True)


def lookup(kind, token, consume=False, **filters):
    query = dict(filters, _id=kind + ":" + digest(token or ""), expires={"$gt": now()})
    table = records()
    return (table.find_one_and_delete if consume else table.find_one)(query)


class Validator(RequestValidator):
    def validate_client_id(self, client_id, request, *args, **kwargs):
        info = client_info(client_id)
        if not info:
            return False
        request.client = SimpleNamespace(client_id=client_id, **info)
        return True

    def validate_redirect_uri(self, client_id, redirect_uri, request, *args, **kwargs):
        return redirect_uri in request.client.urls

    def get_default_redirect_uri(self, client_id, request, *args, **kwargs):
        return None

    def validate_response_type(self, client_id, response_type, client, request, *args, **kwargs):
        return response_type == "code"

    def validate_grant_type(self, client_id, grant_type, client, request, *args, **kwargs):
        return grant_type in GRANTS

    def get_default_scopes(self, *args, **kwargs):
        return ["mcp"]

    def validate_scopes(self, client_id, scopes, *args, **kwargs):
        return set(scopes) == {"mcp"}

    def is_pkce_required(self, *args, **kwargs):
        return True

    def save_authorization_code(self, client_id, code, request, *args, **kwargs):
        store("code", code["code"], 180, client=client_id, redirect=request.redirect_uri,
              challenge=request.code_challenge)

    def client_authentication_required(self, request, *args, **kwargs):
        return True

    def authenticate_client(self, request, *args, **kwargs):
        auth = flask_request.authorization
        cid, secret = request.client_id, request.client_secret
        if auth and auth.type == "basic":
            if cid and cid != auth.username:
                return False
            cid, secret = auth.username, auth.password
        if not self.validate_client_id(cid, request):
            return False
        request.client_id = cid
        return request.client.method == "none" or secrets.compare_digest(
            request.client.hashed, digest(secret or ""))

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        request.saved = lookup("code", code, consume=True, client=client_id)
        request.user, request.scopes = "food", ["mcp"]
        return bool(request.saved)

    def get_code_challenge(self, code, request):
        return request.saved["challenge"]

    def get_code_challenge_method(self, code, request):
        return "S256"

    def confirm_redirect_uri(self, client_id, code, redirect_uri, client, request, *args, **kwargs):
        return redirect_uri == request.saved["redirect"]

    def invalidate_authorization_code(self, *args, **kwargs):
        pass  # Atomically consumed in validate_code.

    def save_bearer_token(self, token, request, *args, **kwargs):
        refresh = token.get("refresh_token") or request.refresh_token
        store("refresh", refresh, 90*86400, client=request.client_id)
        store("access", token["access_token"], token["expires_in"], client=request.client_id,
              family=digest(refresh))

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        request.user = "food"
        return bool(lookup("refresh", refresh_token, client=client.client_id))

    def get_original_scopes(self, *args, **kwargs):
        return ["mcp"]

    def rotate_refresh_token(self, request):
        return False

    def revoke_token(self, token, token_type_hint, request, *args, **kwargs):
        key = digest(token)
        records().delete_many({"client": request.client_id, "$or": [
            {"_id": "refresh:" + key}, {"_id": "access:" + key}, {"family": key}]})


oauth = WebApplicationServer(Validator(), token_expires_in=3600)


@remote.before_request
def checks():
    if not os.getenv("FOOD_PASSWORD_SHA256"):
        abort(503)
    request.max_content_length = 65536
    if request.content_length and request.content_length > 65536:
        abort(413)


@remote.get("/.well-known/oauth-protected-resource")
@remote.get("/.well-known/oauth-protected-resource/mcp")
def resource():
    return dict(resource=RESOURCE, authorization_servers=[BASE], scopes_supported=["mcp"],
                bearer_methods_supported=["header"])


@remote.get("/.well-known/oauth-authorization-server")
@remote.get("/.well-known/oauth-authorization-server/mcp")
@remote.get("/mcp/.well-known/oauth-authorization-server")
def metadata():
    return dict(issuer=BASE, authorization_endpoint=BASE+"/oauth/authorize",
                token_endpoint=BASE+"/oauth/token", registration_endpoint=BASE+"/oauth/register",
                revocation_endpoint=BASE+"/oauth/revoke", scopes_supported=["mcp"],
                response_types_supported=["code"], grant_types_supported=GRANTS,
                token_endpoint_auth_methods_supported=METHODS, code_challenge_methods_supported=["S256"])


@remote.post("/oauth/register")
def register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"error": "invalid_client_metadata"}, 400
    urls = data.get("redirect_uris")
    method = data.get("token_endpoint_auth_method", "client_secret_basic")
    if not isinstance(urls, list) or not 1 <= len(urls) <= 8 or not all(
            isinstance(u, str) and len(u) < 512 and GOOGLE.fullmatch(u) for u in urls):
        return {"error": "invalid_redirect_uri"}, 400
    if method not in METHODS:
        return {"error": "invalid_client_metadata"}, 400
    secret = secrets.token_urlsafe(32)
    cid = serializer().dumps(dict(urls=urls, method=method, hashed=digest(secret)))
    result = dict(client_id=cid, redirect_uris=urls, token_endpoint_auth_method=method,
                  grant_types=GRANTS, response_types=["code"], scope="mcp")
    if method != "none":
        result.update(client_secret=secret, client_secret_expires_at=0)
    return result, 201


@remote.route("/oauth/authorize", methods=["GET", "POST"])
def authorize():
    args = request.args
    if (args.get("resource", RESOURCE) != RESOURCE or args.get("code_challenge_method") != "S256"
            or not re.fullmatch("[A-Za-z0-9_-]{43}", args.get("code_challenge", ""))
            or not args.get("redirect_uri") or any(len(v) != 1 for _, v in args.lists())):
        return {"error": "invalid_request"}, 400
    url = BASE + "/oauth/authorize?" + urlencode(args)
    try:
        scopes, credentials = oauth.validate_authorization_request(url)
        if request.method == "GET":
            return render_template("consent.html", callback=args["redirect_uri"])
        if request.headers.get("Origin") != BASE:
            abort(403)
        if not secrets.compare_digest(digest(request.form.get("password", "")), os.environ["FOOD_PASSWORD_SHA256"]):
            return render_template("consent.html", callback=args["redirect_uri"], failed=True), 401
        headers, body, status = oauth.create_authorization_response(url, scopes=scopes, credentials=credentials)
        # End the form submission on our own origin. Google's subsequent
        # redirects are a separate navigation, outside CSP form-action.
        target = headers.get("Location", "")
        if status != 302 or not target.startswith(args["redirect_uri"] + "?"):
            return {"error": "invalid_redirect_uri"}, 400
        return render_template("return_google.html", target=target), 200, {"Referrer-Policy": "no-referrer"}
    except OAuth2Error:
        return {"error": "invalid_request"}, 400


@remote.post("/oauth/token")
@remote.post("/oauth/revoke")
def exchange():
    if (request.mimetype != "application/x-www-form-urlencoded" or request.args
            or request.form.get("resource", RESOURCE) != RESOURCE):
        return {"error": "invalid_request"}, 400
    operation = oauth.create_token_response if request.path.endswith("token") else oauth.create_revocation_response
    headers, body, status = operation(BASE+request.path, http_method="POST",
                                      body=urlencode(request.form.to_dict(flat=False), doseq=True))
    return body or "", status, headers
