#!/usr/bin/env python3
"""Read a public X (Twitter) post without an API key or login.

Tries three read-only routes in order and returns the first that works:

  1. FxTwitter      api.fxtwitter.com   richest: text, quote, media, counts, article
  2. vxTwitter      api.vxtwitter.com   text, quote, media (no view count)
  3. official oEmbed publish.x.com       text and author name only

Usage:
  python3 xread.py https://x.com/<user>/status/<post_id>
  python3 xread.py <url> --text        # human-readable instead of JSON
  python3 xread.py <url> --only oembed # force a single route
"""

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "xread/1.0 (public post reader)"
TIMEOUT = 15

_STATUS_RE = re.compile(
    r"^(?:https?://)?(?:[\w-]+\.)*"
    r"(?:x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|fixvx\.com)"
    r"/(?:i/web|(?P<user>[A-Za-z0-9_]{1,15}))/status(?:es)?/(?P<id>\d+)",
    re.IGNORECASE,
)


class RouteError(Exception):
    """A route could not produce the post."""


def parse_post_url(url):
    """Return (user, post_id) from a post URL. user is 'i' when the URL has none."""
    m = _STATUS_RE.match(url.strip())
    if not m:
        raise ValueError(f"not a post URL: {url!r}")
    return m.group("user") or "i", m.group("id")


def _get_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise RouteError(f"HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RouteError(f"network error: {getattr(e, 'reason', e)}") from e
    try:
        data = json.loads(body)
    except ValueError as e:
        raise RouteError("response was not JSON") from e
    if not isinstance(data, dict):
        raise RouteError("unexpected JSON shape")
    return data


def _post(source, **fields):
    base = {
        "source": source,
        "url": None,
        "id": None,
        "text": None,
        "author_name": None,
        "author_handle": None,
        "created_at": None,
        "likes": None,
        "reposts": None,
        "replies": None,
        "views": None,
        "media": [],
        "quote": None,
        "article": None,
    }
    base.update(fields)
    return base


# --- route 1: FxTwitter ------------------------------------------------------

def _fx_article(article):
    if not isinstance(article, dict):
        return None
    blocks = (article.get("content") or {}).get("blocks") or []
    body = "\n".join(
        b["text"] for b in blocks if isinstance(b, dict) and b.get("text")
    )
    return {
        "title": article.get("title"),
        "preview": article.get("preview_text"),
        "body": body or None,
    }


def _fx_tweet(t):
    author = t.get("author") or {}
    media = [
        {"type": m.get("type"), "url": m.get("url")}
        for m in ((t.get("media") or {}).get("all") or [])
        if isinstance(m, dict) and m.get("url")
    ]
    quote = t.get("quote")
    return _post(
        "fxtwitter",
        url=t.get("url"),
        id=t.get("id"),
        text=t.get("text"),
        author_name=author.get("name"),
        author_handle=author.get("screen_name"),
        created_at=t.get("created_at"),
        likes=t.get("likes"),
        reposts=t.get("retweets"),
        replies=t.get("replies"),
        views=t.get("views"),
        media=media,
        quote=_fx_tweet(quote) if isinstance(quote, dict) else None,
        article=_fx_article(t.get("article")),
    )


def fetch_fxtwitter(user, post_id):
    data = _get_json(f"https://api.fxtwitter.com/{user}/status/{post_id}")
    tweet = data.get("tweet")
    if data.get("code") != 200 or not isinstance(tweet, dict):
        raise RouteError(f"{data.get('code')} {data.get('message')}")
    return _fx_tweet(tweet)


# --- route 2: vxTwitter ------------------------------------------------------

def _vx_tweet(t):
    media = [
        {"type": m.get("type"), "url": m.get("url")}
        for m in (t.get("media_extended") or [])
        if isinstance(m, dict) and m.get("url")
    ]
    if not media:
        media = [{"type": None, "url": u} for u in (t.get("mediaURLs") or [])]
    quote = t.get("qrt")
    return _post(
        "vxtwitter",
        url=t.get("tweetURL"),
        id=t.get("tweetID"),
        text=t.get("text"),
        author_name=t.get("user_name"),
        author_handle=t.get("user_screen_name"),
        created_at=t.get("date"),
        likes=t.get("likes"),
        reposts=t.get("retweets"),
        replies=t.get("replies"),
        media=media,
        quote=_vx_tweet(quote) if isinstance(quote, dict) and quote else None,
        article=_vx_article(t.get("article")),
    )


def _vx_article(article):
    # vxTwitter gives the title and a preview only, never the full body.
    if not isinstance(article, dict) or not article:
        return None
    return {
        "title": article.get("title"),
        "preview": article.get("preview_text"),
        "body": None,
    }


def fetch_vxtwitter(user, post_id):
    data = _get_json(f"https://api.vxtwitter.com/{user}/status/{post_id}")
    if data.get("text") is None and not data.get("tweetID"):
        raise RouteError(str(data.get("error") or "no post in response"))
    return _vx_tweet(data)


# --- route 3: official oEmbed ------------------------------------------------

class _FirstParagraph(HTMLParser):
    """Collect the text of the first <p> (the post body in oEmbed HTML)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._depth = 0
        self._done = False

    def handle_starttag(self, tag, attrs):
        if self._done:
            return
        if tag == "p":
            self._depth += 1
        elif tag == "br" and self._depth:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "p" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self._done = True

    def handle_data(self, data):
        if self._depth and not self._done:
            self.parts.append(data)


def fetch_oembed(user, post_id):
    post_url = f"https://twitter.com/{user}/status/{post_id}"
    query = urllib.parse.urlencode({"url": post_url, "omit_script": "true"})
    data = _get_json(f"https://publish.x.com/oembed?{query}")
    markup = data.get("html")
    if not markup:
        raise RouteError("no html in response")
    parser = _FirstParagraph()
    parser.feed(markup)
    text = html.unescape("".join(parser.parts)).strip()
    author_url = data.get("author_url") or ""
    handle = author_url.rstrip("/").rsplit("/", 1)[-1] or None
    return _post(
        "oembed",
        url=data.get("url") or post_url,
        id=post_id,
        text=text or None,
        author_name=data.get("author_name"),
        author_handle=handle,
    )


ROUTES = [
    ("fxtwitter", fetch_fxtwitter),
    ("vxtwitter", fetch_vxtwitter),
    ("oembed", fetch_oembed),
]


def read_post(url, only=None):
    """Return (post, errors). post is None when every route failed."""
    user, post_id = parse_post_url(url)
    errors = []
    for name, fetch in ROUTES:
        if only and name != only:
            continue
        try:
            post = fetch(user, post_id)
        except RouteError as e:
            errors.append({"route": name, "error": str(e)})
            continue
        if not post.get("text") and not post.get("media") and not post.get("article"):
            errors.append({"route": name, "error": "empty post"})
            continue
        return post, errors
    return None, errors


def format_text(post, indent=""):
    lines = []
    who = post.get("author_name") or ""
    if post.get("author_handle"):
        who = f"{who} (@{post['author_handle']})".strip()
    lines.append(f"{who}  [{post['source']}]" if not indent else who)
    if post.get("created_at"):
        lines.append(str(post["created_at"]))
    if post.get("text"):
        lines.append("")
        lines.append(post["text"])
    article = post.get("article")
    if article:
        lines.append("")
        lines.append(f"[article] {article.get('title') or ''}".rstrip())
        lines.append(article.get("body") or article.get("preview") or "")
    for m in post.get("media") or []:
        lines.append(f"[{m.get('type') or 'media'}] {m['url']}")
    counts = [
        f"{label} {post[key]}"
        for key, label in (
            ("replies", "replies"),
            ("reposts", "reposts"),
            ("likes", "likes"),
            ("views", "views"),
        )
        if post.get(key) is not None
    ]
    if counts:
        lines.append("")
        lines.append(" / ".join(counts))
    if post.get("quote"):
        lines.append("")
        lines.append("quoted:")
        lines.append(format_text(post["quote"], indent="  "))
    return "\n".join(indent + line if line else line for line in lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read a public X post without an API key.")
    ap.add_argument("url", help="post URL, e.g. https://x.com/<user>/status/<id>")
    ap.add_argument("--text", action="store_true", help="print readable text instead of JSON")
    ap.add_argument("--only", choices=[name for name, _ in ROUTES], help="use one route only")
    args = ap.parse_args(argv)

    try:
        post, errors = read_post(args.url, only=args.only)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    for err in errors:
        print(f"[{err['route']}] failed: {err['error']}", file=sys.stderr)
    if post is None:
        print("error: all routes failed", file=sys.stderr)
        return 1

    if args.text:
        print(format_text(post))
    else:
        print(json.dumps(post, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
