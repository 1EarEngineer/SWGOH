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
            print(f"[gamedata] HTTP {resp.status_code} for {filename}")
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
    print(f"[gamedata] Loaded {len(loc)} localization strings.")
    return loc


def load_units(session: cffi_requests.Session, loc: dict[str, str]) -> dict[str, dict]:
    payload = fetch_gamedata_json(session, "units.json.br")
    items = (payload.get("data", payload) if isinstance(payload, dict) else payload) or []
    units_by_id: dict[str, dict] = {}
    minimal: list[dict] = []

    for u in items:
        if not isinstance(u, dict):
            continue
        base_id = (u.get("baseId") or u.get("id") or "").split(":")[0].upper()
        if not base_id or base_id in units_by_id:
            continue
        name = loc.get(u.get("nameKey") or "") or u.get("name") or base_id
        combat_type = u.get("combatType") or u.get("combat_type") or 1
        rec = {
            "base_id": base_id,
            "name": name,
            "url": f"/{'ships' if combat_type == 2 else 'characters'}/{base_id.lower()}/",
            "combat_type": combat_type,
        }
        units_by_id[base_id] = rec
        minimal.append(rec)

    if minimal:
        UNITS_FILE.write_text(json.dumps(minimal, indent=2), encoding="utf-8")
        print(f"[units] Saved {len(minimal)} units to {UNITS_FILE}.")
    return units_by_id


def inspect_bundle_sources(session: cffi_requests.Session, loc: dict[str, str]) -> None:
    for fname in ("galacticBundle.json", "powerUpBundle.json", "linkedStoreItem.json"):
        payload = fetch_gamedata_json(session, fname)
        items = (payload.get("data", payload) if isinstance(payload, dict) else payload) or []
        print(f"[inspect] {fname}: count={len(items)}")
        if items:
            sample = items[-1]
            print(f"[inspect] {fname} keys={list(sample.keys())}")
            print(f"[inspect] {fname} last_item={json.dumps(sample)[:600]}")


def sync_comlink(units_by_id: dict[str, dict]) -> None:
    guild_id = os.environ.get("SWGOH_GUILD_ID", "").strip()
    comlink_url = os.environ.get("COMLINK_URL", "http://localhost:3000").strip()

    from swgoh_comlink import SwgohComlink

    comlink = SwgohComlink(url=comlink_url)
    for _ in range(15):
        try:
            if comlink.get_readyz():
                break
        except Exception:
            time.sleep(1)

    # Inspect live game events & segmented content for any bundle/store data
    try:
        events = comlink.get_events()
        ev_list = events.get("gameEvent", []) if isinstance(events, dict) else []
        print(f"[comlink] get_events count={len(ev_list)}")
        for ev in ev_list[:3]:
            print(f"[comlink] sample event keys={list(ev.keys())}")
            break
    except Exception as exc:
        print(f"[comlink] get_events error: {exc}")

    for ns in ("CLIENT", "STORE", "WEBSTORE"):
        try:
            seg = comlink.get_segmented_content(content_name_space=ns)
            print(f"[comlink] segmented({ns}) keys={list(seg.keys()) if isinstance(seg, dict) else type(seg)}")
        except Exception as exc:
            print(f"[comlink] segmented({ns}) error: {exc}")

    if not guild_id:
        return

    guild = comlink.get_guild(guild_id=guild_id)
    members = guild.get("member") or guild.get("guild", {}).get("member") or []
    print(f"[guild] Comlink resolved {len(members)} members for guild {guild_id}.")

    rosters: dict[str, dict] = {}
    for m in members:
        player_id = m.get("playerId")
        if not player_id:
            continue
        try:
            p = comlink.get_player(player_id=player_id)
        except Exception:
            continue
        ally_code = str(p.get("allyCode") or "").strip()
        if not ally_code:
            continue

        gp = None
        for stat in p.get("profileStat", []):
            if stat.get("nameKey") == "STAT_GALACTIC_POWER_ACQUIRED_NAME":
                try:
                    gp = int(stat.get("value"))
                except Exception:
                    pass
                break

        compact_units = []
        for u in p.get("rosterUnit", []):
            def_id = (u.get("definitionId") or "").split(":")[0].upper()
            if not def_id:
                continue
            meta = units_by_id.get(def_id, {})
            compact_units.append(
                {
                    "base_id": def_id,
                    "name": meta.get("name", def_id),
                    "rarity": u.get("currentRarity", 0),
                    "gear_level": u.get("currentTier", 1),
                    "relic_tier": (u.get("relic") or {}).get("currentTier", 1),
                    "combat_type": meta.get("combat_type", 1),
                }
            )

        rosters[ally_code] = {
            "data": {
                "ally_code": ally_code,
                "name": p.get("name", f"Player {ally_code}"),
                "galactic_power": gp,
            },
            "units": compact_units,
        }

    if rosters:
        GUILD_ROSTERS_FILE.write_text(
            json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "rosters": rosters}),
            encoding="utf-8",
        )
        print(f"[guild] Saved {len(rosters)} guild rosters to {GUILD_ROSTERS_FILE}.")


def main() -> None:
    session = cffi_requests.Session(impersonate="chrome")
    loc = load_localization(session)
    units_by_id = load_units(session, loc)
    inspect_bundle_sources(session, loc)
    sync_comlink(units_by_id)


if __name__ == "__main__":
    main()
