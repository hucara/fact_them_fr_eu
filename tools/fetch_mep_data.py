#!/usr/bin/env python3
"""Refresh the MEP data the site build reads, and commit the result:

    assets/photos/<ep_id>.jpg   official EP photo, resized (© European Union – EP, reuse with credit)
    data/mep_roles.json         current committee / delegation / group / EP roles per MEP

    python3 tools/fetch_mep_data.py [--db PATH] [--refresh]

MEP ids come from the EP full list (https://www.europarl.europa.eu/meps/en/full-list/xml),
so the tool needs no database. Photos and roles already present are kept unless --refresh.
The EP Open Data API allows 500 requests / 5 min: 429s are retried with backoff.
Run it when MEPs change (a weekly job, or by hand after a sitting with replacements).
"""
import argparse
import concurrent.futures as cf
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PHOTOS = ROOT / "assets" / "photos"
ROLES = ROOT / "data" / "mep_roles.json"
API = "https://data.europarl.europa.eu/api/v2"
LIST_XML = "https://www.europarl.europa.eu/meps/en/full-list/xml"
# A browser UA and Accept header: the EP's CDN refuses some bare clients (403).
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/130 Safari/537.36", "Accept": "application/xml, application/json, image/*, */*"}
KEEP = ("COMMITTEE_PARLIAMENTARY", "DELEGATION", "EU_POLITICAL_GROUP", "EU_INSTITUTION")
TODAY = date.today().isoformat()


def fetch(url, timeout=30, tries=6):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == tries - 1:
                raise
            time.sleep(int(e.headers.get("Retry-After") or 0) or 10 * (i + 1))


def current_ep_ids():
    root = ET.fromstring(fetch(LIST_XML))
    ids = [m.findtext("id") for m in root.iter("mep")]
    if len(ids) < 600:   # a truncated or refused answer must not look like "everyone left"
        sys.exit(f"EP list has only {len(ids)} MEPs: refusing to continue")
    return ids


def photo(ep, refresh):
    dst = PHOTOS / f"{ep}.jpg"
    if dst.exists() and not refresh:
        return True
    try:
        raw = fetch(f"https://www.europarl.europa.eu/mepphoto/{ep}.jpg")
    except Exception as e:  # noqa: BLE001
        print(f"  ! photo {ep}: {e}")
        return False
    if raw[:2] != b"\xff\xd8":   # not a JPEG (an HTML error page)
        print(f"  ! photo {ep}: not a JPEG")
        return False
    tmp = dst.with_suffix(".tmp.jpg")
    tmp.write_bytes(raw)
    # 330 px on the long side covers the largest use (132 px) at 2x. sips on macOS, Pillow elsewhere.
    if shutil.which("sips"):
        subprocess.run(["sips", "-Z", "330", "-s", "formatOptions", "70", str(tmp), "--out", str(dst)], capture_output=True)
    else:
        try:
            from PIL import Image
            im = Image.open(tmp)
            im.thumbnail((330, 330))
            im.convert("RGB").save(dst, "JPEG", quality=70, optimize=True)
        except ImportError:
            shutil.copy(tmp, dst)
    tmp.unlink(missing_ok=True)
    return dst.exists()


def memberships(ep):
    d = json.loads(fetch(f"{API}/meps/{ep}?format=application%2Fld%2Bjson"))["data"][0]
    out = []
    for m in d.get("hasMembership", []):
        per = m.get("memberDuring") or {}
        cls = (m.get("membershipClassification") or "").rsplit("/", 1)[-1]
        if (per.get("endDate") and per["endDate"] < TODAY) or not cls.startswith(KEEP):
            continue
        out.append({"org": m.get("organization", ""), "role": (m.get("role") or "").rsplit("/", 1)[-1],
                    "cls": cls, "from": per.get("startDate", "")})
    return out


def org(oid):
    d = json.loads(fetch(f"{API}/corporate-bodies/{oid.split('/')[-1]}?format=application%2Fld%2Bjson"))["data"][0]
    alt = d.get("altLabel") or {}
    return {"abbr": d.get("label", ""), "name": alt.get("en") or d.get("label", "")}


def safe(fn, arg):
    try:
        return fn(arg)
    except Exception as e:  # noqa: BLE001
        print(f"  ! {fn.__name__}({arg}): {e}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="re-download photos and roles already present")
    a = ap.parse_args()
    PHOTOS.mkdir(parents=True, exist_ok=True)
    ROLES.parent.mkdir(parents=True, exist_ok=True)

    ids = current_ep_ids()
    print(f"EP list: {len(ids)} MEPs")
    with cf.ThreadPoolExecutor(8) as ex:
        ok = sum(ex.map(lambda e: photo(e, a.refresh), ids))
    print(f"photos: {ok}/{len(ids)}")

    data = json.loads(ROLES.read_text()) if ROLES.exists() and not a.refresh else {"meps": {}, "orgs": {}}
    todo = [e for e in ids if e not in data["meps"]]
    with cf.ThreadPoolExecutor(4) as ex:
        for ep, res in zip(todo, ex.map(lambda e: safe(memberships, e), todo)):
            if res is not None:
                data["meps"][ep] = res
    orgs = sorted({x["org"] for v in data["meps"].values() for x in v} - set(data["orgs"]))
    with cf.ThreadPoolExecutor(4) as ex:
        for oid, res in zip(orgs, ex.map(lambda o: safe(org, o), orgs)):
            if res is not None:
                data["orgs"][oid] = res
    data["fetched"] = TODAY
    ROLES.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    print(f"roles: {len(data['meps'])} MEPs, {len(data['orgs'])} bodies → {ROLES.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
