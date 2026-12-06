# my-first-repo
test

## xread

Read a public X post without an API key or login. Tries FxTwitter, then
vxTwitter, then the official oEmbed endpoint, and prints the first result.

```
python3 xread.py https://x.com/<user>/status/<post_id>          # JSON
python3 xread.py https://x.com/<user>/status/<post_id> --text   # readable
python3 xread.py <url> --only oembed                            # one route only
python3 -m unittest test_xread                                  # offline tests
```

Read-only, public posts with a known URL only (no search, private posts,
bookmarks or posting).
