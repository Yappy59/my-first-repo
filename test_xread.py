"""Offline tests for xread: the three routes are stubbed with canned responses."""

import io
import json
import unittest
import urllib.error
from unittest import mock

import xread

FX = {
    "code": 200,
    "message": "OK",
    "tweet": {
        "url": "https://x.com/alice/status/123",
        "id": "123",
        "text": "hello",
        "author": {"name": "Alice", "screen_name": "alice"},
        "created_at": "Sun Dec 06 12:00:00 +0000 2026",
        "likes": 5,
        "retweets": 2,
        "replies": 1,
        "views": 100,
        "media": {"all": [{"type": "photo", "url": "https://pbs.twimg.com/a.jpg"}]},
        "quote": {
            "url": "https://x.com/bob/status/99",
            "id": "99",
            "text": "quoted text",
            "author": {"name": "Bob", "screen_name": "bob"},
        },
    },
}

VX = {
    "tweetURL": "https://twitter.com/alice/status/123",
    "tweetID": "123",
    "text": "hello",
    "user_name": "Alice",
    "user_screen_name": "alice",
    "date": "Sun Dec 06 12:00:00 +0000 2026",
    "likes": 5,
    "retweets": 2,
    "replies": 1,
    "mediaURLs": ["https://pbs.twimg.com/a.jpg"],
    "media_extended": [{"type": "image", "url": "https://pbs.twimg.com/a.jpg"}],
    "qrt": {"text": "quoted text", "user_screen_name": "bob", "tweetID": "99"},
}

OEMBED = {
    "url": "https://twitter.com/alice/status/123",
    "author_name": "Alice",
    "author_url": "https://twitter.com/alice",
    "html": '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">hello &amp; bye<br>'
    'line2 <a href="https://t.co/x">pic.twitter.com/x</a></p>&mdash; Alice (@alice) '
    '<a href="https://twitter.com/alice/status/123">December 6, 2026</a></blockquote>',
}


def fake_urlopen(responses):
    """responses: host -> dict payload, or int HTTP status to fail with."""

    def _open(req, timeout=None):
        host = req.full_url.split("/")[2]
        value = responses[host]
        if isinstance(value, int):
            raise urllib.error.HTTPError(req.full_url, value, "err", {}, io.BytesIO(b""))
        if isinstance(value, Exception):
            raise value
        resp = mock.MagicMock()
        resp.read.return_value = (
            value if isinstance(value, bytes) else json.dumps(value).encode()
        )
        resp.__enter__.return_value = resp
        return resp

    return _open


class ParseUrl(unittest.TestCase):
    def test_variants(self):
        for url in (
            "https://x.com/alice/status/123",
            "https://twitter.com/alice/status/123?s=20",
            "https://mobile.twitter.com/alice/status/123/photo/1",
            "x.com/alice/status/123",
            "https://fxtwitter.com/alice/status/123",
        ):
            self.assertEqual(xread.parse_post_url(url), ("alice", "123"), url)

    def test_no_user(self):
        self.assertEqual(xread.parse_post_url("https://x.com/i/web/status/123"), ("i", "123"))

    def test_rejects_other(self):
        for url in ("https://x.com/alice", "https://example.com/alice/status/123", "hello"):
            with self.assertRaises(ValueError):
                xread.parse_post_url(url)


class Routes(unittest.TestCase):
    URL = "https://x.com/alice/status/123"

    def read(self, responses, **kw):
        with mock.patch("urllib.request.urlopen", fake_urlopen(responses)):
            return xread.read_post(self.URL, **kw)

    def test_first_route(self):
        post, errors = self.read({"api.fxtwitter.com": FX})
        self.assertEqual(errors, [])
        self.assertEqual(post["source"], "fxtwitter")
        self.assertEqual(post["text"], "hello")
        self.assertEqual(post["author_handle"], "alice")
        self.assertEqual(post["views"], 100)
        self.assertEqual(post["media"], [{"type": "photo", "url": "https://pbs.twimg.com/a.jpg"}])
        self.assertEqual(post["quote"]["text"], "quoted text")
        self.assertEqual(post["quote"]["author_handle"], "bob")

    def test_falls_back_to_second(self):
        post, errors = self.read({"api.fxtwitter.com": 500, "api.vxtwitter.com": VX})
        self.assertEqual(post["source"], "vxtwitter")
        self.assertEqual(post["text"], "hello")
        self.assertIsNone(post["views"])
        self.assertEqual(post["media"][0]["url"], "https://pbs.twimg.com/a.jpg")
        self.assertEqual(post["quote"]["text"], "quoted text")
        self.assertEqual(errors, [{"route": "fxtwitter", "error": "HTTP 500"}])

    def test_falls_back_to_third(self):
        post, errors = self.read(
            {
                "api.fxtwitter.com": {"code": 404, "message": "NOT_FOUND"},
                "api.vxtwitter.com": b"<html>down</html>",
                "publish.x.com": OEMBED,
            }
        )
        self.assertEqual(post["source"], "oembed")
        self.assertEqual(post["text"], "hello & bye\nline2 pic.twitter.com/x")
        self.assertEqual(post["author_name"], "Alice")
        self.assertEqual(post["author_handle"], "alice")
        self.assertEqual([e["route"] for e in errors], ["fxtwitter", "vxtwitter"])

    def test_all_fail(self):
        post, errors = self.read(
            {
                "api.fxtwitter.com": 500,
                "api.vxtwitter.com": TimeoutError("timed out"),
                "publish.x.com": 404,
            }
        )
        self.assertIsNone(post)
        self.assertEqual(len(errors), 3)

    def test_only(self):
        post, errors = self.read({"publish.x.com": OEMBED}, only="oembed")
        self.assertEqual(post["source"], "oembed")
        self.assertEqual(errors, [])

    def test_text_output(self):
        post, _ = self.read({"api.fxtwitter.com": FX})
        out = xread.format_text(post)
        self.assertIn("Alice (@alice)  [fxtwitter]", out)
        self.assertIn("hello", out)
        self.assertIn("quoted:", out)
        self.assertIn("  quoted text", out)


if __name__ == "__main__":
    unittest.main()
