"""A stand-in for Microsoft's sign-in service: same addresses, real signed tokens."""

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

TENANT, CLIENT, SECRET = "11111111-2222-3333-4444-555555555555", "my-client", "my-secret"


class FakeEntra:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.person = {"oid": "oid-1", "preferred_username": "asha@example.com", "name": "Asha", "roles": ["Maintainer"]}
        self.override: dict = {}
        self.codes: dict = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, status, body=None, **headers):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                for k, v in {"Content-Type": "application/json", "Content-Length": str(len(data)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == f"/{TENANT}/v2.0/.well-known/openid-configuration":
                    self.send(200, {"issuer": f"{fake.url}/{TENANT}/v2.0", "authorization_endpoint": f"{fake.url}/authorize",
                                    "token_endpoint": f"{fake.url}/token", "jwks_uri": f"{fake.url}/keys"})
                elif url.path == "/keys":
                    k = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(fake.key.public_key()))
                    self.send(200, {"keys": [{**k, "kid": "k1", "use": "sig", "alg": "RS256"}]})
                elif url.path == "/authorize":
                    q = {k: v[0] for k, v in parse_qs(url.query).items()}
                    code = f"code-{len(fake.codes)}"
                    fake.codes[code] = q
                    self.send(302, Location=q["redirect_uri"] + "?" + urlencode({"code": code, "state": q["state"]}))
                else:
                    self.send(404, {"error": "unknown"})

            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                q = fake.codes.pop(form.get("code"), None)
                challenge = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                if not q or form["client_secret"] != SECRET or challenge != q["code_challenge"] or form["redirect_uri"] != q["redirect_uri"]:
                    return self.send(400, {"error": "invalid_grant", "error_description": "AADSTS: refused"})
                now = int(time.time())
                claims = {"iss": f"{fake.url}/{TENANT}/v2.0", "aud": CLIENT, "iat": now, "exp": now + 600, "sub": "sub", "nonce": q["nonce"], **fake.person, **fake.override}
                self.send(200, {"id_token": jwt.encode(claims, fake.signer or fake.key, algorithm="RS256", headers={"kid": "k1"})})

        self.signer = None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
