---
name: view-image-urls
user-invocable: false
description: View image URLs (prnt.sc, imgur, gyazo, ibb.co, .png/.jpg) + JS-walled pages (X.com, twitter.com, Instagram, LinkedIn) + Odoo ir.attachment. Download+Read first; load on pasted image URLs.
---

### Seeing an image or a page the owner sent

#### An image: download it, then open it with the Read tool

The Read tool shows a local image, so no browser is needed. `Read` on a URL and WebFetch do not work.

```bash
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
OUT=$(mktemp --suffix=.png)
# direct image URL
curl -sSL -A "$UA" "$IMAGE_URL" -o "$OUT"
# wrapper page (prnt.sc, imgur.com/<id>, gyazo, ibb.co): the picture is in its static og:image tag
curl -sSL -A "$UA" "$WRAPPER_URL" -o "$OUT.html"
IMG=$(grep -oiE 'og:image[^>]*content="[^"]*"' "$OUT.html" | grep -oE 'https?://[^"]+' | tail -1)
curl -sSL -A "$UA" -e "$WRAPPER_URL" "$IMG" -o "$OUT"
file "$OUT"        # must say PNG/JPEG/… image data, more than a few KB
```

- `error code: 520` or a tiny answer means the browser `User-Agent` was missing.
- No `og:image` on prnt.sc / Lightshot means the screenshot was removed or has expired; say that. gyazo and others serve a default picture for a dead link, so look at what you downloaded.
- If a CDN gives the image only to a real browser, open it in Playwright and take a screenshot.

#### A post on X, Instagram, Facebook or LinkedIn: Playwright

The text is built by JavaScript, so it needs a browser. Playwright is installed and enabled in every managed project; call it directly.

1. `browser_navigate` to the direct post URL (`https://x.com/<user>/status/<id>`).
2. `browser_wait_for` the content; before that the page is empty.
3. `browser_snapshot` gives the text, author, time and replies. Add `browser_take_screenshot` when the look matters.
4. On a "Log in to see more" wall open the same URL once more; it is not shown every time. Mirrors such as nitter are mostly dead. If the wall stays, report exactly what was visible and attach the screenshot.

Say that something cannot be read only after you tried this, and say what you did get.

#### An attachment on a client message

An Odoo `ir.attachment`, a mail attachment or a file on a ticket is as much a part of the message as its text. Fetch `attachment_ids` with the message, read each one (`ir.attachment.read(fields=['name','mimetype','datas'])`, base64 in `datas`), write it to a file and open it with the Read tool before you interpret the text. The full recipe is in `skills/odoo-client-messaging/read-with-attachments.md`.
