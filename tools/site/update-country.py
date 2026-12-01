#!/usr/bin/env python3
"""Install the latest verified DB-IP country database without interrupting readers."""
import gzip
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PAGE = "https://db-ip.com/db/download/ip-to-country-lite"
DEST = Path("/var/lib/hyperlist-geoip")


def main():
    page = subprocess.check_output(["curl", "-fsSL", "--max-time", "45", PAGE], text=True)
    # Match the checksum in the MMDB section, not the CSV archive above it.
    section = page.split("<dd>MMDB</dd>", 1)[1]
    digest = re.search(r'SHA1SUM</dt>\s*<dd[^>]*>([0-9a-f]{40})</dd>', section)[1]
    url = re.search(r"https://download\.db-ip\.com/free/dbip-country-lite-\d{4}-\d{2}\.mmdb\.gz", section)[0]
    DEST.mkdir(parents=True, exist_ok=True)
    db = DEST / "country.mmdb"
    marker = DEST / "country.sha1"
    if db.is_file() and marker.is_file() and marker.read_text().strip() == digest:
        return
    with tempfile.TemporaryDirectory(dir=DEST) as path:
        archive = Path(path) / "country.gz"
        subprocess.run(["curl", "-fsSL", "--max-time", "90", "-o", archive, url], check=True)
        candidate = Path(path) / "country.mmdb"
        with gzip.open(archive, "rb") as src, candidate.open("wb") as out:
            shutil.copyfileobj(src, out)
        # DB-IP publishes the checksum of the decompressed database.
        with candidate.open("rb") as f:
            if hashlib.file_digest(f, "sha1").hexdigest() != digest:
                raise ValueError("DB-IP database checksum mismatch")
        subprocess.run(["mmdblookup", "--file", candidate, "--ip", "1.1.1.1",
                        "country", "iso_code"], check=True, stdout=subprocess.DEVNULL)
        candidate.chmod(0o644)
        os.replace(candidate, db)
        stamp = Path(path) / "checksum"
        stamp.write_text(digest + "\n")
        os.replace(stamp, marker)
        print(f"Installed {url.rsplit('/', 1)[1]}")


if __name__ == "__main__":
    main()
