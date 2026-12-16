"""
X の初回承認。手元のパソコンで実行する（GitHub Actions では使わない）。

ブラウザが開くので、@PricelessPAW でログインした状態で「アプリを許可」を押す。
取得した更新トークンと暗号化の鍵は、リポジトリの外の
「秘密情報_絶対共有しない」フォルダに保存する。画面には表示しない。
"""

import base64
import hashlib
import os
import secrets
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

SECRET_DIR = Path(__file__).resolve().parent.parent.parent / "秘密情報_絶対共有しない"
REDIRECT_URI = "http://127.0.0.1:8000/callback"
SCOPES = "tweet.read tweet.write users.read offline.access media"
AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"


def read_client() -> tuple[str, str]:
    text = (SECRET_DIR / "x_client.txt").read_text(encoding="utf-8-sig")
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return values["CLIENT_ID"].strip(), values["CLIENT_SECRET"].strip()


def build_authorize_url(client_id: str, state: str, verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="),
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query, quote_via=quote)}"


def wait_for_code(state: str, timeout: int = 300) -> str:
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            params = {k: v[0] for k, v in parse_qs(url.query).items()}
            ok = url.path == "/callback" and params.get("state") == state
            if ok:
                result.update(params)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            message = "受け付けました。この画面は閉じてください。" if ok else "not found"
            self.wfile.write(message.encode())

        def log_message(self, *args):  # URL に含まれるコードを画面に出さない
            pass

    deadline = time.time() + timeout
    with HTTPServer(("127.0.0.1", 8000), Handler) as server:
        server.timeout = 5
        while not result and time.time() < deadline:
            server.handle_request()

    if "code" not in result:
        raise RuntimeError(f"承認を受け取れませんでした: {result.get('error', '時間切れ')}")
    return result["code"]


def main() -> int:
    client_id, client_secret = read_client()
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    url = build_authorize_url(client_id, state, verifier)

    print("ブラウザで @PricelessPAW にログインしていることを確認して、許可してください。")
    print(f"ブラウザが開かない場合は、次の URL を開いてください:\n{url}")
    webbrowser.open(url)
    code = wait_for_code(state)

    resp = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        },
        auth=(client_id, client_secret),
        timeout=30,
    )
    if not resp.ok:
        print(f"トークンの取得に失敗しました: {resp.status_code} {resp.text}")
        return 1
    refresh_token = resp.json().get("refresh_token")
    if not refresh_token:
        print("更新トークンが返りませんでした。アプリの設定を確認してください。")
        return 1

    (SECRET_DIR / "x_refresh_token.txt").write_text(refresh_token, encoding="utf-8")
    key_path = SECRET_DIR / "x_state_key.txt"
    if not key_path.exists():
        key_path.write_text(base64.urlsafe_b64encode(os.urandom(32)).decode(), encoding="utf-8")
    print(f"完了しました。保存先: {SECRET_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
