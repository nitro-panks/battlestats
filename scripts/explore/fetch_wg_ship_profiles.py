"""Fetch WG encyclopedia/ships (identity + stock default_profile) for every ship.

Exploration tooling. The payload is WG data: write it outside the repo and do
not commit it.

    WG_APP_ID=... python scripts/explore/fetch_wg_ship_profiles.py OUT.json
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

URL = "https://api.worldofwarships.com/wows/encyclopedia/ships/"
FIELDS = ",".join([
    "ship_id", "ship_id_str", "name", "nation", "type", "tier",
    "is_premium", "is_special", "has_demo_profile",
    "default_profile.artillery", "default_profile.torpedoes",
    "default_profile.atbas", "default_profile.hull",
    "default_profile.armour", "default_profile.concealment",
    "default_profile.mobility", "default_profile.fire_control",
    "default_profile.fighters", "default_profile.torpedo_bomber",
    "default_profile.dive_bomber",
])


def main(out_path):
    app_id = os.environ["WG_APP_ID"]
    ships, page, pages = {}, 1, 1
    while page <= pages:
        qs = urllib.parse.urlencode({
            "application_id": app_id, "fields": FIELDS,
            "limit": 100, "page_no": page,
        })
        with urllib.request.urlopen(f"{URL}?{qs}", timeout=30) as resp:
            body = json.load(resp)
        if body.get("status") != "ok":
            raise SystemExit(f"WG error on page {page}: {body.get('error')}")
        pages = body["meta"]["page_total"]
        ships.update(body["data"])
        print(f"page {page}/{pages}: {len(ships)} ships", file=sys.stderr)
        page += 1
        time.sleep(0.2)
    with open(out_path, "w") as fh:
        json.dump(ships, fh)


if __name__ == "__main__":
    main(sys.argv[1])
