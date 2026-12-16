import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import brotli
from curl_cffi import requests as cffi_requests

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

PACKS_FILE = DATA_DIR / "packs.json"
UNITS_FILE = DATA_DIR / "units.json"
GUILD_ROSTERS_FILE = DATA_DIR / "guild_rosters.json"
ACTIVE_STORE_FILE = DATA_DIR / "active_store.json"

GAMEDATA_BASE = "https://raw.githubusercontent.com/swgoh-utils/gamedata/main"


def clean_loc(text: str) -> str:
    s = re.sub(r"\[/?(?:c|[0-9a-fA-F]{6}|-|b|i)\]", "", text or "")
    return " ".join(s.replace("\\n", " ").split()).strip()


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
                loc[k] = clean_loc(v)
    elif isinstance(data, list):
        for row in data:
            if isinstance(row, dict) and row.get("id") and isinstance(row.get("value"), str):
                loc[row["id"]] = clean_loc(row["value"])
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


def normalize_relic(val: int | None) -> int | None:
    if not isinstance(val, int) or val <= 0:
        return None
    if val >= 3:
        return min(9, val - 2)
    return None


def extract_units_from_bundle(obj, units_by_id: dict[str, dict], upgrade_defs: dict[str, dict], found: dict[str, dict], seen_refs: set[str]) -> None:
    if isinstance(obj, list):
        for item in obj:
            extract_units_from_bundle(item, units_by_id, upgrade_defs, found, seen_refs)
        return
    if not isinstance(obj, dict):
        return

    for ref_key in ("unitUpgradeId", "upgradeId"):
        ref_val = obj.get(ref_key)
        if isinstance(ref_val, str) and ref_val in upgrade_defs and ref_val not in seen_refs:
            seen_refs.add(ref_val)
            extract_units_from_bundle(upgrade_defs[ref_val], units_by_id, upgrade_defs, found, seen_refs)

    raw_unit = None
    for k in ("unitId", "baseId", "unitBaseId", "defId", "characterId", "id"):
        v = obj.get(k)
        if isinstance(v, str):
            cand = v.split(":")[0].upper()
            if cand in units_by_id:
                raw_unit = cand
                break
            if k == "id" and v in upgrade_defs and v not in seen_refs:
                seen_refs.add(v)
                extract_units_from_bundle(upgrade_defs[v], units_by_id, upgrade_defs, found, seen_refs)

    if raw_unit:
        meta = units_by_id[raw_unit]
        is_ship = meta.get("combat_type") == 2
        rarity = obj.get("rarity") or obj.get("currentRarity") or obj.get("starLevel")
        relic_val = obj.get("relicTier")
        if relic_val is None and isinstance(obj.get("relic"), dict):
            relic_val = obj["relic"].get("currentTier")
        target_relic = None if is_ship else normalize_relic(relic_val)
        target_stars = rarity if (is_ship or (not target_relic and isinstance(rarity, int))) else None

        existing = found.get(raw_unit)
        if not existing:
            found[raw_unit] = {
                "baseId": raw_unit,
                "name": meta["name"],
                "isShip": is_ship,
                "targetRelic": target_relic or (None if is_ship or target_stars else 5),
                "targetStars": target_stars or (7 if is_ship else None),
            }
        else:
            if target_relic and (not existing["targetRelic"] or target_relic > existing["targetRelic"]):
                existing["targetRelic"] = target_relic
            if target_stars and (not existing["targetStars"] or target_stars > existing["targetStars"]):
                existing["targetStars"] = target_stars

    for v in obj.values():
        if isinstance(v, (dict, list)):
            extract_units_from_bundle(v, units_by_id, upgrade_defs, found, seen_refs)


def resolve_bundle_text(entry: dict, loc: dict[str, str]) -> tuple[str, str]:
    title = ""
    desc = ""
    for tab in entry.get("tabs", []) or []:
        if not isinstance(tab, dict):
            continue
        if not title and tab.get("title"):
            title = loc.get(tab["title"], "")
        if not desc and tab.get("description"):
            desc = loc.get(tab["description"], "")

    for k in ("titleKey", "nameKey", "primaryTextKey"):
        if not title and isinstance(entry.get(k), str):
            title = loc.get(entry[k], "")

    if not desc and isinstance(entry.get("info"), str):
        desc = loc.get(entry["info"], "")

    bid = str(entry.get("id") or "bundle")
    if not title:
        title = bid.replace("_", " ").title()
    return title, desc[:180]


def sync_packs_from_gamedata(session: cffi_requests.Session, loc: dict[str, str], units_by_id: dict[str, dict]) -> None:
    upgrade_payload = fetch_gamedata_json(session, "unitUpgrade.json")
    upgrade_items = (upgrade_payload.get("data", upgrade_payload) if isinstance(upgrade_payload, dict) else upgrade_payload) or []
    upgrade_defs = {u["id"]: u for u in upgrade_items if isinstance(u, dict) and u.get("id")}

    gb_payload = fetch_gamedata_json(session, "galacticBundle.json")
    gb_items = (gb_payload.get("data", gb_payload) if isinstance(gb_payload, dict) else gb_payload) or []

    active_overrides: dict[str, dict] = {}
    only_active = False
    if ACTIVE_STORE_FILE.exists():
        try:
            cfg = json.loads(ACTIVE_STORE_FILE.read_text(encoding="utf-8"))
            only_active = bool(cfg.get("onlyActive", False))
            for item in cfg.get("packs", []):
                if item.get("id"):
                    active_overrides[item["id"].lower()] = item
        except Exception as exc:
            print(f"[packs] Warning reading active_store.json: {exc}")

    packs = []
    # Reverse chronological order so newest Lightspeed Bundles appear first
    for entry in reversed(gb_items):
        if not isinstance(entry, dict):
            continue
        bid = str(entry.get("id") or "").strip()
        if not bid:
            continue

        override = active_overrides.get(bid.lower())
        if only_active and not override:
            continue

        found_units: dict[str, dict] = {}
        extract_units_from_bundle(entry, units_by_id, upgrade_defs, found_units, set())
        if not found_units:
            continue

        title, desc = resolve_bundle_text(entry, loc)
        unit_list = list(found_units.values())
        max_relic = max((u["targetRelic"] or 0 for u in unit_list), default=0)
        summary = desc or (
            f"{len(unit_list)} unit{'s' if len(unit_list) != 1 else ''}"
            + (f" up to Relic {max_relic}" if max_relic > 0 else "")
        )

        slug_hint = bid.lower().replace("_", "-")
        packs.append(
            {
                "id": bid.lower(),
                "name": (override or {}).get("name") or title,
                "priceUsd": (override or {}).get("priceUsd"),
                "isActiveStore": bool(override),
                "summary": summary,
                "url": (override or {}).get("url") or f"https://swgoh.gg/packs/{slug_hint}/",
                "units": unit_list,
            }
        )

    if packs:
        PACKS_FILE.write_text(
            json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "packs": packs}, indent=2),
            encoding="utf-8",
        )
        print(f"[packs] Saved {len(packs)} bundles from swgoh-utils/gamedata to {PACKS_FILE}.")


def sync_guild_rosters_comlink(units_by_id: dict[str, dict]) -> None:
    guild_id = os.environ.get("SWGOH_GUILD_ID", "").strip()
    comlink_url = os.environ.get("COMLINK_URL", "http://localhost:3000").strip()
    if not guild_id:
        print("[guild] SWGOH_GUILD_ID not set; skipping guild roster sync.")
        return

    from swgoh_comlink import SwgohComlink

    comlink = SwgohComlink(url=comlink_url)
    for _ in range(15):
        try:
            if comlink.get_readyz():
                break
        except Exception:
            time.sleep(1)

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
    sync_packs_from_gamedata(session, loc, units_by_id)
    sync_guild_rosters_comlink(units_by_id)


if __name__ == "__main__":
    main()
