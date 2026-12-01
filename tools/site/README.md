# hyperlist.top

Source pages live in `site/` (`/zh/`, `/en/`, Chinese legal pages at `/privacy` and `/terms`, English ones under `/en/`). The server is `superlist-sg`; the account service on `sg.hyperlist.top` has its own nginx site and web root and is not touched here.

| File | Installed at |
| --- | --- |
| `hyperlist-home.nginx` | `/etc/nginx/sites-available/hyperlist-home` |
| `language.js` | `/usr/local/lib/hyperlist-site/language.js` (njs 0.8: no `for...of`) |
| `update-country.py` | `/usr/local/lib/hyperlist-site/update-country.py` |
| `hyperlist-geoip.service`, `.timer` | `/etc/systemd/system/` |

`/` redirects by: the `hl_language` cookie set from the 中 / EN switch, then the DB-IP country (mainland China → `/zh/`; Hong Kong, Macao, Taiwan or unknown → `Accept-Language`; elsewhere `/en/`). The timer checks DB-IP Lite daily and installs a new month only after its SHA-1 matches. DB-IP Lite is CC BY 4.0; keep the "IP Geolocation by DB-IP" footer link.

Deploy: back up `/etc/nginx` and `/var/www/hyperlist-home`, unpack `site/` into `/var/www/hyperlist-home.next` with `COPYFILE_DISABLE=1`, install the config, and swap directories only after `nginx -t` passes. Access logs stay off for these server blocks because the privacy policy says the server keeps no web access logs.
