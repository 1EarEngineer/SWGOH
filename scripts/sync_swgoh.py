import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import brotli
from curl_cffi import requests as cffi_requests

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

UNITS_FILE = DATA_DIR / "units.json"
GUILD_ROSTERS_FILE = DATA_DIR / "guild_rosters.json"
GAMEDATA_BASE = "https://raw.githubusercontent.com/swgoh-utils/gamedata/main"


def fetch_gamedata_json(session: cffi_requests.Session, filename: str):
    try:
        resp = session.get(f"{GAMEDATA_BASE}/{filename}", timeout=30)
        if resp.status_code != 200:
            return None
        raw = brotli.decompress(resp.content) if filename.endswith(".br") else resp.content
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        print(f"[gamedata] Failed parsing {filename}: {exc}")
        return None


def load_localization(session: cffi_requests.Session) -> dict[str, str]:
    payload = fetch_gamedata_json(session, "Loc_ENG_US.txt.json.br")
    if not payload:
        return {}
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    loc: dict[str, str] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, str):
                loc[k] = v
    elif isinstance(data, list):
        for row in data:
            if isinstance(row, dict) and row.get("id") and isinstance(row.get("value"), str):
                loc[row["id"]] = row["value"]
    return loc


def inspect_sources(session: cffi_requests.Session, loc: dict[str, str]) -> None:
    # 1. List any store/bundle/pack files in swgoh-utils/gamedata
    try:
        r = session.get("https://api.github.com/repos/swgoh-utils/gamedata/contents?ref=main", timeout=20)
        if r.status_code == 200:
            names = [f["name"] for f in r.json() if any(w in f["name"].lower() for w in ("store", "bundle", "pack", "offer", "lightspeed", "era"))]
            print(f"[gamedata] relevant files={names}")
    except Exception as exc:
        print(f"[gamedata] list error: {exc}")

    # 2. Inspect galacticBundle info & tabs
    gb = fetch_gamedata_json(session, "galacticBundle.json")
    gb_items = (gb.get("data", gb) if isinstance(gb, dict) else gb) or []
    if gb_items:
        sample = gb_items[-1]
        print(f"[galacticBundle] last id={sample.get('id')}")
        print(f"[galacticBundle] last info={json.dumps(sample.get('info'))[:500]}")
        print(f"[galacticBundle] last tabs={json.dumps(sample.get('tabs'))[:500]}")

    # 3. Inspect Comlink segmented content & event store links
    comlink_url = os.environ.get("COMLINK_URL", "http://localhost:3000").strip()
    from swgoh_comlink import SwgohComlink

    comlink = SwgohComlink(url=comlink_url)
    for _ in range(15):
        try:
            if comlink.get_readyz():
                break
        except Exception:
            time.sleep(1)

    for ns in ("CLIENT", "STORE", "WEBSTORE"):
        try:
            seg = comlink.get_segmented_content(content_name_space=ns)
            content = seg.get("content", []) if isinstance(seg, dict) else []
            print(f"[comlink] segmented({ns}) count={len(content)}")
            if content:
                print(f"[comlink] segmented({ns}) sample={json.dumps(content[0])[:600]}")
        except Exception as exc:
            print(f"[comlink] segmented({ns}) error: {exc}")

    try:
        events = comlink.get_events()
        now_ms = int(time.time() * 1000)
        linked = []
        for ev in (events.get("gameEvent", []) if isinstance(events, dict) else []):
            lid = ev.get("linkedStoreItemId")
            if lid:
                active = any(
                    int(inst.get("startTime", 0)) <= now_ms <= int(inst.get("endTime", 0))
                    for inst in ev.get("instance", [])
                )
                linked.append({"id": ev.get("id"), "name": loc.get(ev.get("nameKey", ""), ev.get("id")), "linkedStoreItemId": lid, "active": active})
        print(f"[comlink] events with linkedStoreItemId={len(linked)} sample={json.dumps(linked[:5])[:600]}")
    except Exception as exc:
        print(f"[comlink] events error: {exc}")


def main() -> None:
    session = cffi_requests.Session(impersonate="chrome")
    loc = load_localization(session)
    inspect_sources(session, loc)


if __name__ == "__main__":
    main()
