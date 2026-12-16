"""X 投稿のテスト。通信はしない。実行: python -m unittest discover -s tests"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import post_to_x
import x_text
from cryptography.fernet import Fernet

CAPTION = """🐾SILKFULL 猫用プレミアムウェットフード（マグロ味）🐾

「春は、猫ちゃんのごはんを見直したい季節」

✔︎シルクフィブロイン（絹由来成分）配合で腎臓ケア・腸内環境をサポート
✔︎マグロ・米油・ココナッツオイルなど、素材を選んだ配合

━━━━━━━━━━
📦35g入り・275円
━━━━━━━━━━

#SILKFULL #猫のごはん #PricelessPAW
"""


class TextTest(unittest.TestCase):
    def test_weight(self):
        self.assertEqual(x_text.weight("abc"), 3)
        self.assertEqual(x_text.weight("あい🐾"), 6)

    def test_shorten_keeps_title_cta_and_tags(self):
        text = x_text.shorten(CAPTION)
        self.assertLessEqual(x_text.weight(text), x_text.LIMIT)
        self.assertTrue(text.startswith("🐾SILKFULL"))
        self.assertIn(x_text.CTA, text)
        self.assertTrue(text.endswith("#SILKFULL #猫のごはん #PricelessPAW"))
        self.assertNotIn("275円", text)

    def test_long_title_is_truncated(self):
        text = x_text.shorten("あ" * 300 + "\n\n#a #b #c")
        self.assertLessEqual(x_text.weight(text), x_text.LIMIT)
        self.assertIn("…", text)

    def test_url_is_removed(self):
        for text in (
            x_text.build_text("本文\nhttps://priceless-paw.com/x", None),
            x_text.build_text(None, "本文 https://priceless-paw.com/x"),
        ):
            self.assertNotIn("http", text)
            self.assertIn("本文", text)

    def test_x_caption_has_priority(self):
        self.assertEqual(x_text.build_text(CAPTION, "Xだけの文"), "Xだけの文")


class TokenTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(post_to_x, "STATE_PATH", Path(tmp.name) / "s" / "t.enc")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.key = Fernet.generate_key().decode()

    def test_seed_then_saved_then_new_seed(self):
        self.assertEqual(post_to_x.load_refresh_token(self.key, "seed1"), "seed1")
        post_to_x.save_refresh_token(self.key, "seed1", "token2")
        self.assertNotIn(b"token2", post_to_x.STATE_PATH.read_bytes())
        self.assertEqual(post_to_x.load_refresh_token(self.key, "seed1"), "token2")
        self.assertEqual(post_to_x.load_refresh_token(self.key, "seed9"), "seed9")


class PushTest(unittest.TestCase):
    """手元の一時リポジトリで、本物の git を使って確かめる"""

    def test_push_succeeds_even_if_remote_advanced(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def run(cwd, *args):
            done = subprocess.run(
                ["git", *post_to_x.GIT_IDENTITY, *args],
                cwd=cwd, check=True, capture_output=True, text=True,
            )
            return done.stdout

        run(root, "init", "--bare", "-b", "main", "remote.git")
        run(root, "clone", "remote.git", "a")
        a, b = root / "a", root / "b"
        (a / "first").write_text("1")
        run(a, "add", "-A")
        run(a, "commit", "-m", "first")
        run(a, "push", "-u", "origin", "main")
        run(root, "clone", "remote.git", "b")
        (b / "other").write_text("2")
        run(b, "add", "-A")
        run(b, "commit", "-m", "other")
        run(b, "push")

        with mock.patch.object(post_to_x, "REPO_ROOT", a), \
             mock.patch.object(post_to_x, "STATE_PATH", a / "state" / "x_token.enc"):
            post_to_x.save_refresh_token(Fernet.generate_key().decode(), "s", "t")
            post_to_x.commit_and_push_state()

        files = run(root / "remote.git", "ls-tree", "-r", "--name-only", "main")
        self.assertIn("state/x_token.enc", files)
        self.assertIn("other", files)


class MainTest(unittest.TestCase):
    ENV = {
        "X_POST_ENABLED": "true", "X_CLIENT_ID": "id", "X_CLIENT_SECRET": "sec",
        "X_REFRESH_SEED": "seed", "X_STATE_KEY": Fernet.generate_key().decode(),
    }

    def test_disabled_does_nothing(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(post_to_x, "sync_repo") as sync, \
             mock.patch.object(post_to_x.requests, "post") as post:
            self.assertEqual(post_to_x.main(), 0)
        sync.assert_not_called()
        post.assert_not_called()

    def _run(self, push_error=None, env=None, state=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        (folder / "caption.txt").write_text(CAPTION, encoding="utf-8")
        (folder / "01.png").write_bytes(b"png")
        calls = []
        if state:
            (folder / "t.enc").write_bytes(state)

        def fake_post(url, **kwargs):
            calls.append((url.rsplit("/2/", 1)[1], kwargs))
            resp = mock.Mock()
            resp.json.return_value = {
                "access_token": "AT", "refresh_token": "NEW", "data": {"id": "1"},
            }
            return resp

        with mock.patch.dict(os.environ, {**self.ENV, **(env or {})}), \
             mock.patch.object(post_to_x, "STATE_PATH", folder / "t.enc"), \
             mock.patch.object(post_to_x, "sync_repo"), \
             mock.patch.object(post_to_x, "find_today_folder", return_value=folder), \
             mock.patch.object(post_to_x, "commit_and_push_state",
                               side_effect=push_error or (lambda: calls.append(("push", {})))), \
             mock.patch.object(post_to_x.requests, "post", side_effect=fake_post):
            code = post_to_x.main()
        return code, calls

    def test_pushes_new_token_before_posting(self):
        code, calls = self._run()
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in calls], ["oauth2/token", "push", "media/upload", "tweets"])
        self.assertEqual(calls[-1][1]["json"]["media"], {"media_ids": ["1"]})

    def test_attaches_at_most_four_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for i in range(6):
                (folder / f"{i}.png").write_bytes(b"png")
            self.assertEqual([p.name for p in post_to_x.usable_images(folder)],
                             ["0.png", "1.png", "2.png", "3.png"])

    def test_broken_key_fails_without_calling_api(self):
        code, calls = self._run(env={"X_STATE_KEY": "not-a-key"}, state=b"x")
        self.assertEqual(code, 1)
        self.assertEqual(calls, [])

    def test_push_failure_stops_before_posting(self):
        code, calls = self._run(subprocess.CalledProcessError(1, "git"))
        self.assertEqual(code, 1)
        self.assertEqual([c[0] for c in calls], ["oauth2/token"])


if __name__ == "__main__":
    unittest.main()
