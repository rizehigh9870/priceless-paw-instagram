"""
Priceless PAW X 自動投稿スクリプト

GitHub の変数 X_POST_ENABLED が "true" のときだけ動く。それ以外は何もしない。

認証は OAuth 2.0。投稿に使うアクセストークンは 2 時間で切れるため、毎回
「更新トークン」で取り直す。更新トークンは使うと新しいものに替わることがあるので、
暗号化して state/x_token.enc に保存し、投稿する前に GitHub へ push する。

必要な環境変数（GitHub の Secrets から渡す）:
- X_CLIENT_ID / X_CLIENT_SECRET : 開発者コンソールのアプリのもの
- X_REFRESH_SEED                : x_seed.py で取った最初の更新トークン
- X_STATE_KEY                   : 保存ファイルの暗号化に使う鍵
"""

import hashlib
import json
import mimetypes
import os
import subprocess
import sys
from pathlib import Path

import requests

from common import (
    REPO_ROOT,
    find_today_folder,
    generate_caption,
    get_today_str,
    load_images,
    load_text_file,
    log,
)
from x_text import build_text

API_BASE = "https://api.x.com/2"
TOKEN_URL = f"{API_BASE}/oauth2/token"
STATE_PATH = REPO_ROOT / "state" / "x_token.enc"

MAX_IMAGES = 4  # 公式の定義は20枚だが、実際に試すまでは安全側の4枚にする
MAX_IMAGE_BYTES = 5 * 1024 * 1024
GIT_IDENTITY = (
    "-c", "user.name=github-actions[bot]",
    "-c", "user.email=github-actions[bot]@users.noreply.github.com",
)


# ------------------------------------------------------------
# git
# ------------------------------------------------------------
def git(*args: str) -> None:
    subprocess.run(["git", *GIT_IDENTITY, *args], cwd=REPO_ROOT, check=True, timeout=120)


def pull_rebase() -> None:
    try:
        git("pull", "--rebase")
    except subprocess.CalledProcessError:
        # rebase の途中で止まると、後続のフォルダ移動やコミットが壊れるので元に戻す
        subprocess.run(["git", "rebase", "--abort"], cwd=REPO_ROOT, check=False, timeout=60)
        raise


def sync_repo() -> None:
    """順番待ちだった実行は古い状態を取り出していることがあるので、最新にする"""
    pull_rebase()


def commit_and_push_state(attempts: int = 3) -> None:
    git("add", str(STATE_PATH.relative_to(REPO_ROOT)))
    git("commit", "-m", "chore: X の認証情報を更新 [auto]")
    for attempt in range(1, attempts + 1):
        try:
            pull_rebase()
            git("push")
            return
        except subprocess.CalledProcessError:
            if attempt == attempts:
                log(
                    "認証情報を push できませんでした。次回 invalid_grant が出たら、"
                    "x_seed.py を実行して X_REFRESH_SEED を登録し直してください。"
                )
                raise
            log(f"push に失敗しました。やり直します（{attempt}/{attempts}）")


# ------------------------------------------------------------
# 更新トークンの保存
# ------------------------------------------------------------
def _fingerprint(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def load_refresh_token(key: str, seed: str) -> str:
    """
    保存ファイルの更新トークンを返す。
    ファイルが無い、読めない、または Secrets の X_REFRESH_SEED が入れ直されていた
    場合は、seed を使う。
    """
    from cryptography.fernet import Fernet, InvalidToken

    if STATE_PATH.exists():
        try:
            state = json.loads(Fernet(key).decrypt(STATE_PATH.read_bytes()))
            if state["seed"] == _fingerprint(seed):
                return state["refresh_token"]
        except InvalidToken:
            log("保存ファイルを読めないため、X_REFRESH_SEED を使います。")
    return seed


def save_refresh_token(key: str, seed: str, refresh_token: str) -> None:
    from cryptography.fernet import Fernet

    state = {"seed": _fingerprint(seed), "refresh_token": refresh_token}
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_bytes(Fernet(key).encrypt(json.dumps(state).encode()))


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, str]:
    """(アクセストークン, 次に使う更新トークン) を返す。値はログに出さないこと"""
    resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        auth=(client_id, client_secret),
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["access_token"], data.get("refresh_token") or refresh_token


# ------------------------------------------------------------
# 投稿
# ------------------------------------------------------------
def upload_image(path: Path, access_token: str) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    with path.open("rb") as f:
        resp = requests.post(
            f"{API_BASE}/media/upload",
            headers={"Authorization": f"Bearer {access_token}"},
            files={"media": (path.name, f, mime)},
            data={"media_category": "tweet_image"},
            timeout=60,
        )
    resp.raise_for_status()
    return resp.json()["data"]["id"]


def create_post(text: str, media_ids: list[str], access_token: str) -> str:
    payload: dict = {"text": text}
    if media_ids:
        payload["media"] = {"media_ids": media_ids}
    resp = requests.post(
        f"{API_BASE}/tweets",
        headers={"Authorization": f"Bearer {access_token}"},
        json=payload,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["data"]["id"]


def usable_images(folder: Path) -> list[Path]:
    images = []
    for path in load_images(folder):
        if path.stat().st_size > MAX_IMAGE_BYTES:
            log(f"5MB を超えるため X には添付しません: {path.name}")
            continue
        images.append(path)
    return images[:MAX_IMAGES]


def main() -> int:
    if os.environ.get("X_POST_ENABLED") != "true":
        log("X_POST_ENABLED が true ではないため、X への投稿はスキップします。")
        return 0

    names = ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_SEED", "X_STATE_KEY")
    values = {name: os.environ.get(name, "").strip() for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        log(f"エラー: Secrets が未設定です: {', '.join(missing)}")
        return 1

    try:
        sync_repo()

        folder = find_today_folder()
        if folder is None:
            log(f"今日({get_today_str()})の投稿対象フォルダが見つかりません。スキップします。")
            return 0

        caption = load_text_file(folder / "caption.txt")
        x_caption = load_text_file(folder / "x_caption.txt")
        if not caption and not x_caption:
            product_url = load_text_file(folder / "product_url.txt")
            if not product_url:
                log("エラー: caption.txt も product_url.txt もありません。X 投稿を中止します。")
                return 1
            caption = generate_caption(product_url)
        text = build_text(caption, x_caption)
        images = usable_images(folder)

        seed = values["X_REFRESH_SEED"]
        key = values["X_STATE_KEY"]
        old_token = load_refresh_token(key, seed)
        access_token, new_token = refresh_access_token(
            values["X_CLIENT_ID"], values["X_CLIENT_SECRET"], old_token
        )
        if new_token != old_token:
            save_refresh_token(key, seed, new_token)
            commit_and_push_state()

        log(f"X に投稿します: {folder.name}（画像 {len(images)} 枚）\n{text}")
        media_ids = [upload_image(path, access_token) for path in images]
        post_id = create_post(text, media_ids, access_token)
        log(f"X 投稿完了！ post_id={post_id}")

    except requests.HTTPError as e:
        log(f"X の API でエラーが発生しました: {e}")
        if e.response is not None:
            log(f"レスポンス内容: {e.response.text}")
        return 1
    except (requests.RequestException, subprocess.SubprocessError, ValueError, KeyError) as e:
        # ValueError / KeyError は、鍵の形が違う、保存内容が壊れている場合など
        log(f"X 投稿でエラーが発生しました: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
