# hyperlist.top

Source pages live in `site/` (`/zh/`, `/en/`, Chinese legal pages at `/privacy` and `/terms`, English ones under `/en/`). The server is `superlist-sg`; the account service on `sg.hyperlist.top` has its own nginx site and web root (`/var/www/superlist-sg`). The desktop sign-in page links to `sg.hyperlist.top/privacy` and `/terms`, which are served from that web root: whenever `site/privacy.html`, `site/terms.html` or `site/style.css` change, copy those three files there too (back the directory up first).

| File | Installed at |
| --- | --- |
| `hyperlist-home.nginx` | `/etc/nginx/sites-available/hyperlist-home` |
| `language.js` | `/usr/local/lib/hyperlist-site/language.js` (njs 0.8: no `for...of`) |
| `update-country.py` | `/usr/local/lib/hyperlist-site/update-country.py` |
| `hyperlist-geoip.service`, `.timer` | `/etc/systemd/system/` |

`/` redirects by: the `hl_language` cookie set from the 中 / EN switch, then the DB-IP country (mainland China → `/zh/`; Hong Kong, Macao, Taiwan or unknown → `Accept-Language`; elsewhere `/en/`). The timer checks DB-IP Lite daily and installs a new month only after its SHA-1 matches. DB-IP Lite is CC BY 4.0; keep the "IP Geolocation by DB-IP" footer link.

Deploy: back up `/etc/nginx` and `/var/www/hyperlist-home`, unpack `site/` into `/var/www/hyperlist-home.next` with `COPYFILE_DISABLE=1`, install the config, and swap directories only after `nginx -t` passes. Access logs stay off for these server blocks because the privacy policy says the server keeps no web access logs.

## Promo videos (not in Git)

The product videos and their posters are served from `/var/www/hyperlist-media/video/` through the `/video/` location, so a site redeploy (which swaps `/var/www/hyperlist-home`) never touches them. Names carry the date so they can be cached for 30 days; a new cut gets a new name and the pages are updated to match.

| File on the server | Made from |
| --- | --- |
| `hyperlist-promo-zh-20261201.mp4` | `超级清单-宣传片-中文-16x9.mp4` (84 s, 1920×1080, H.264 + AAC, moov at the front) |
| `hyperlist-promo-zh-20261201.jpg` | `封面-中文-16x9.png`, re-encoded as JPEG |
| `hyperlist-promo-en-20261201.mp4` | `HyperList-promo-EN-16x9.mp4` |
| `hyperlist-promo-en-20261201.jpg` | `Cover-EN-16x9.png`, re-encoded as JPEG |

Upload with `scp` into the directory (mode 644), then check `curl -I -H 'Range: bytes=0-1' https://hyperlist.top/video/<file>` returns `206`.
