import json
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus

import brotli
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

PACKS_FILE = DATA_DIR / "packs.json"
UNITS_FILE = DATA_DIR / "units.json"
GUILD_ROSTERS_FILE = DATA_DIR / "guild_rosters.json"
ACTIVE_STORE_FILE = DATA_DIR / "active_store.json"

GAMEDATA_BASE = "https://raw.githubusercontent.com/swgoh-utils/gamedata/main"
CF_MARKERS = ("Just a moment...", "cf-browser-verification", "Attention Required!", "Verify you are human", "Sorry, you have been blocked")
NON_UNIT_PACK_RE = re.compile(r"\b(?:crystals?|datacron|kyrotech|ability\s+mat|signal|relic\s+(?:ascension|amplifier)|gyrda|calendar|salvage|credit|energy|mod\s+bundle|omega|zeta|omicron|hyperdrive)\b", re.I)

DEFAULT_STORE_CATALOG = [
    {"key": "lots_ii", "name": "Lord of the Sith LSB II", "substr": ["lordofthesith"], "any": ["ii", "2"], "none": ["iii", "3"], "unitAll": ["ARCTROOPER501ST", "YWINGCLONEWARS"], "priceUsd": 24.99, "status": "ACTIVE", "tag": "50% OFF", "url": "https://swgoh.gg/packs/lord_of_the_sith_lsb_ii/"},
    {"key": "kenobi_iii", "name": "Master Kenobi Lightspeed III", "substr": ["kenobi"], "any": ["iii", "3"], "none": ["ii", "2"], "unitAll": ["COMMANDERAHSOKATANO", "WATTAMBOR", "NEGOTIATOR"], "priceUsd": 34.99, "status": "ACTIVE", "tag": None, "url": "https://swgoh.gg/packs/master_kenobi_lightspeed_iii/"},
    {"key": "kam_ii", "name": "Ki-Adi-Mundi Lightspeed II", "substr": ["kiadimundi"], "any": [], "none": ["iii", "3"], "unitAll": ["KIADIMUNDI"], "singleUnit": True, "priceUsd": 19.99, "status": "UPCOMING", "tag": None, "url": "https://swgoh.gg/packs/kiadimundi_lightspeed_ii_web_pc/"},
    {"key": "bb_cavalry", "name": "Bad Batch Cavalry LSB", "substr": ["badbatch", "cavalry"], "any": [], "none": [], "unitAll": ["BATCHERS3", "CROSSHAIRS3"], "priceUsd": 14.99, "status": "UPCOMING", "tag": None, "url": "https://swgoh.gg/packs/bad_batch_cavalry_lsb/"},
    {"key": "pirate_king", "name": "Pirate King Lightspeed", "substr": ["pirateking"], "any": [], "none": [], "unitAll": ["ITHANO", "VANE"], "priceUsd": 49.99, "status": "UPCOMING", "tag": None, "url": "https://swgoh.gg/packs/pirate_king_lightspeed/"},
    {"key": "jabba_wrath", "name": "Jabba's Wrath Lightspeed", "substr": ["jabbawrath"], "any": [], "none": [], "unitAll": ["KRRSANTAN", "OUTRIDER"], "priceUsd": 29.99, "status": "UPCOMING", "tag": None, "url": "https://swgoh.gg/packs/jabbas_wrath_lightspeed/"},
    {"key": "perm_c3po", "name": "C-3PO Lightspeed Bundle", "substr": ["c3po"], "any": [], "none": [], "unitAll": [], "priceUsd": 14.99, "status": "PERMANENT", "tag": "New/Path", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_chewie", "name": "Chewbacca Lightspeed", "substr": ["chewbacca"], "any": [], "none": ["pirate", "jabba"], "unitAll": [], "priceUsd": 24.99, "status": "PERMANENT", "tag": "New/Path", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_din", "name": "Din Djarin Lightspeed Bundle", "substr": ["dindjarin"], "any": [], "none": [], "unitAll": [], "priceUsd": 19.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_finalizer", "name": "Finalizer Lightspeed Bundle", "substr": ["finalizer"], "any": [], "none": [], "unitAll": [], "priceUsd": 19.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_gas", "name": "General Skywalker Lightspeed", "substr": ["generalskywalker"], "any": [], "none": [], "unitAll": [], "priceUsd": 49.99, "status": "PERMANENT", "tag": "New/Path", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_geo", "name": "Geonosian Lightspeed Bundle", "substr": ["geonosian"], "any": [], "none": [], "unitAll": [], "priceUsd": 14.99, "status": "PERMANENT", "tag": "New/Path", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_padme", "name": "Padmé Amidala Lightspeed Bundle", "substr": ["padmeamidala"], "any": [], "none": [], "unitAll": [], "priceUsd": 24.99, "status": "PERMANENT", "tag": "New/Path", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_raddus", "name": "Raddus Lightspeed Bundle", "substr": ["raddus"], "any": [], "none": [], "unitAll": [], "priceUsd": 19.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_res", "name": "Resistance Lightspeed Bundle", "substr": ["resistance"], "any": [], "none": ["rey", "jeditraining", "rising", "vanguard"], "unitAll": [], "priceUsd": 9.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_rjt", "name": "Rey (Jedi Training) Lightspeed", "substr": ["reyjeditraining"], "any": [], "none": [], "unitAll": [], "priceUsd": 9.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_sote", "name": "Shadows of the Empire Lightspeed", "substr": ["shadowsoftheempire"], "any": [], "none": [], "unitAll": [], "priceUsd": 9.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_sk", "name": "Starkiller Lightspeed Bundle", "substr": ["starkiller"], "any": [], "none": [], "unitAll": [], "priceUsd": 49.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
    {"key": "perm_slkr", "name": "Supreme Leader Lightspeed Bundle", "substr": ["supremeleader"], "any": [], "none": [], "unitAll": [], "priceUsd": 9.99, "status": "PERMANENT", "tag": "New Player", "url": "https://swgoh.gg/packs/"},
]


def is_blocked(text: str | None) -> bool:
    return not text or any(m in text for m in CF_MARKERS)


def clean_loc(text: str) -> str:
    s = re.sub(r"\[/?(?:c|[0-9a-fA-F]{6}|-|b|i)\]", "", text or "")
    s = " ".join(s.replace("\\n", " ").split()).strip()
    return re.sub(r"^MERGE\s+UNITS\s+", "", s, flags=re.I)


def smart_title(raw: str) -> str:
    out = []
    for i, w in enumerate(raw.replace("_", " ").split()):
        lw = w.lower()
        if lw in ("i", "ii", "iii", "iv", "v", "lsb", "lst", "gas", "slkr", "jmk", "lv"):
            out.append(w.upper())
        elif lw in ("3po", "c3po", "c-3po"):
            out.append("C-3PO")
        elif i > 0 and lw in ("of", "the", "and", "in", "to", "for"):
            out.append(lw)
        else:
            out.append(w.capitalize())
    return " ".join(out).replace("C C-3PO", "C-3PO")


def norm_alnum(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]", "", s)


def tokenize(text: str) -> set[str]:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"\blsb\b", "lightspeed bundle", s)
    return set(re.findall(r"[a-z0-9]+", s))


def fetch_gamedata_json(session: cffi_requests.Session, filename: str):
    try:
        resp = session.get(f"{GAMEDATA_BASE}/{filename}", timeout=30)
        if resp.status_code != 200:
            return None
        raw = brotli.decompress(resp.content) if filename.endswith(".br") else resp.content
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        print(f"[gamedata] Failed {filename}: {exc}")
        return None


def load_localization(session: cffi_requests.Session) -> dict[str, str]:
    payload = fetch_gamedata_json(session, "Loc_ENG_US.txt.json.br")
    if not payload:
        return {}
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    loc: dict[str, str] = {}
    if isinstance(data, dict):
        loc = {k: clean_loc(v) for k, v in data.items() if isinstance(v, str)}
    elif isinstance(data, list):
        loc = {r["id"]: clean_loc(r["value"]) for r in data if isinstance(r, dict) and r.get("id") and isinstance(r.get("value"), str)}
    print(f"[gamedata] Loaded {len(loc)} localization strings.")
    return loc


def load_units(session: cffi_requests.Session, loc: dict[str, str]) -> dict[str, dict]:
    payload = fetch_gamedata_json(session, "units.json.br")
    items = (payload.get("data", payload) if isinstance(payload, dict) else payload) or []
    units_by_id, minimal = {}, []
    for u in items:
        if not isinstance(u, dict):
            continue
        base_id = (u.get("baseId") or u.get("id") or "").split(":")[0].upper()
        if not base_id or base_id in units_by_id:
            continue
        name = loc.get(u.get("nameKey") or "") or u.get("name") or base_id
        ct = u.get("combatType") or u.get("combat_type") or 1
        rec = {"base_id": base_id, "name": name, "url": f"/{'ships' if ct == 2 else 'characters'}/{base_id.lower()}/", "combat_type": ct}
        units_by_id[base_id] = rec
        minimal.append(rec)
    if minimal:
        UNITS_FILE.write_text(json.dumps(minimal, indent=2), encoding="utf-8")
        print(f"[units] Saved {len(minimal)} units.")
    return units_by_id


def normalize_relic(val: int | None) -> int | None:
    return min(9, val - 2) if isinstance(val, int) and val >= 3 else None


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
            found[raw_unit] = {"baseId": raw_unit, "name": meta["name"], "isShip": is_ship, "targetRelic": target_relic or (None if is_ship or target_stars else 5), "targetStars": target_stars or (7 if is_ship else None)}
        else:
            if target_relic and (not existing["targetRelic"] or target_relic > existing["targetRelic"]):
                existing["targetRelic"] = target_relic
            if target_stars and (not existing["targetStars"] or target_stars > existing["targetStars"]):
                existing["targetStars"] = target_stars
    for v in obj.values():
        if isinstance(v, (dict, list)):
            extract_units_from_bundle(v, units_by_id, upgrade_defs, found, seen_refs)


def resolve_bundle_text(entry: dict, loc: dict[str, str]) -> tuple[str, str]:
    title, desc = "", ""
    for tab in entry.get("tabs", []) or []:
        if isinstance(tab, dict):
            if not title and tab.get("title"):
                title = loc.get(tab["title"], "")
            if not desc and tab.get("description"):
                desc = loc.get(tab["description"], "")
    for k in ("titleKey", "nameKey", "primaryTextKey"):
        if not title and isinstance(entry.get(k), str):
            title = loc.get(entry[k], "")
    bid = str(entry.get("id") or "bundle")
    return (title or smart_title(bid)), desc[:180]


def fetch_live_store_via_proxy(session: cffi_requests.Session) -> list[dict]:
    proxy_url = os.environ.get("PACKS_PROXY_URL", "").strip()
    if not proxy_url:
        return []
    target = "https://swgoh.gg/packs/"
    try:
        if "{url}" in proxy_url:
            resp = session.get(proxy_url.replace("{url}", quote_plus(target)), timeout=30)
        elif proxy_url.endswith(("=", "url=", "?u=")):
            resp = session.get(f"{proxy_url}{quote_plus(target)}", timeout=30)
        else:
            resp = session.get(target, proxies={"http": proxy_url, "https": proxy_url}, timeout=30)
        if resp.status_code != 200 or is_blocked(resp.text):
            return []
    except Exception:
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    root = soup.select_one("main") or soup
    live_items: dict[str, dict] = {}
    for a in root.select('a[href*="/packs/"]'):
        href = a.get("href") or ""
        m = re.search(r"/packs/([a-z0-9_-]+)/?", href, re.I)
        if not m or m.group(1).lower() in ("all", "lightspeed"):
            continue
        slug = m.group(1).lower()
        container = a
        for parent in a.parents:
            if parent.name in ("body", "html", "main"):
                break
            links = {xm.group(1).lower() for x in parent.select('a[href*="/packs/"]') if (xm := re.search(r"/packs/([a-z0-9_-]+)/?", x.get("href") or "", re.I)) and xm.group(1).lower() not in ("all", "lightspeed")}
            if len(links) > 1:
                break
            container = parent
            if re.search(r"\$\s*\d+", parent.get_text(" ", strip=True)):
                break
        text = " ".join(container.get_text(" ", strip=True).split())
        if re.search(r"\bended\b", text, re.I):
            continue
        pm = re.search(r"\$\s*(\d+(?:\.\d{1,2})?)", text)
        if not pm:
            continue
        title = " ".join((a.select_one("h2, h3, h4, .title, strong") or a).get_text(" ", strip=True).split())
        if NON_UNIT_PACK_RE.search(title) and not re.search(r"lightspeed|lsb", title, re.I):
            continue
        status = "UPCOMING" if re.search(r"\bstarts in\b", text, re.I) else ("PERMANENT" if re.search(r"\b(?:new players|choose your path)\b", text, re.I) else "ACTIVE")
        tag_m = re.search(r"(\d+%\s*OFF)", text, re.I)
        live_items[slug] = {"key": slug, "name": title or smart_title(slug), "tokens": tokenize(f"{slug} {title}"), "priceUsd": float(pm.group(1)), "status": status, "tag": tag_m.group(1).upper() if tag_m else None, "url": href if href.startswith("http") else f"https://swgoh.gg{'' if href.startswith('/') else '/'}{href}"}
    return list(live_items.values())


def match_live_pack(bid: str, title: str, live_packs: list[dict]) -> dict | None:
    b_tokens = tokenize(f"{bid} {title}")
    b_num = {t for t in b_tokens if t in ("i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5")}
    best_score, best = 0.0, None
    for lp in live_packs:
        l_num = {t for t in lp["tokens"] if t in ("i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5")}
        if b_num and l_num and b_num != l_num:
            continue
        overlap = len(b_tokens & lp["tokens"])
        if overlap:
            score = overlap / max(1, len(b_tokens | lp["tokens"]))
            if score > best_score:
                best_score, best = score, lp
    return best if best_score >= 0.45 else None


def match_default_rule(bid: str, title: str, unit_ids: set[str], overrides: dict[str, dict]) -> dict | None:
    if bid.lower() in overrides:
        return overrides[bid.lower()]
    norm_text = norm_alnum(f"{bid} {title}")
    tokens = tokenize(f"{bid} {title}")
    for rule in DEFAULT_STORE_CATALOG:
        if any(n in norm_text for n in rule["none"]):
            continue
        unit_match = bool(rule["unitAll"]) and all(u in unit_ids for u in rule["unitAll"]) and (not rule.get("singleUnit") or len(unit_ids) == 1)
        text_match = all(s in norm_text for s in rule["substr"]) and (not rule["any"] or any(a in tokens for a in rule["any"]))
        if unit_match or text_match:
            return rule
    return None


def sync_packs_from_gamedata(session: cffi_requests.Session, loc: dict[str, str], units_by_id: dict[str, dict]) -> None:
    upgrade_payload = fetch_gamedata_json(session, "unitUpgrade.json")
    upgrade_items = (upgrade_payload.get("data", upgrade_payload) if isinstance(upgrade_payload, dict) else upgrade_payload) or []
    upgrade_defs = {u["id"]: u for u in upgrade_items if isinstance(u, dict) and u.get("id")}

    gb_payload = fetch_gamedata_json(session, "galacticBundle.json")
    gb_items = (gb_payload.get("data", gb_payload) if isinstance(gb_payload, dict) else gb_payload) or []
    live_packs = fetch_live_store_via_proxy(session)

    overrides: dict[str, dict] = {}
    if ACTIVE_STORE_FILE.exists():
        try:
            for item in json.loads(ACTIVE_STORE_FILE.read_text(encoding="utf-8")).get("packs", []):
                if item.get("id"):
                    overrides[item["id"].lower()] = item
        except Exception as exc:
            print(f"[packs] active_store.json warning: {exc}")

    packs, seen_rule_keys = [], set()
    for entry in reversed(gb_items):
        if not isinstance(entry, dict):
            continue
        bid = str(entry.get("id") or "").strip()
        if not bid:
            continue

        found_units: dict[str, dict] = {}
        extract_units_from_bundle(entry, units_by_id, upgrade_defs, found_units, set())
        if not found_units:
            continue

        title, desc = resolve_bundle_text(entry, loc)
        unit_list = list(found_units.values())
        unit_ids = set(found_units.keys())
        max_relic = max((u["targetRelic"] or 0 for u in unit_list), default=0)
        clean_summary = desc if (desc and "Units included in the Lightspeed Bundle" not in desc) else f"{len(unit_list)} unit{'s' if len(unit_list) != 1 else ''}" + (f" up to Relic {max_relic}" if max_relic > 0 else "")

        store_meta = overrides.get(bid.lower()) or (match_live_pack(bid, title, live_packs) if live_packs else None) or match_default_rule(bid, title, unit_ids, overrides)
        if store_meta and store_meta.get("key"):
            if store_meta["key"] in seen_rule_keys:
                continue
            seen_rule_keys.add(store_meta["key"])

        packs.append({
            "id": bid.lower(),
            "name": (store_meta or {}).get("name") or title,
            "priceUsd": (store_meta or {}).get("priceUsd"),
            "status": (store_meta or {}).get("status", "CATALOG"),
            "discountTag": (store_meta or {}).get("tag"),
            "summary": clean_summary,
            "url": (store_meta or {}).get("url") or "https://swgoh.gg/packs/",
            "units": unit_list,
        })

    if packs:
        PACKS_FILE.write_text(json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "packs": packs}, indent=2), encoding="utf-8")
        print(f"[packs] Saved {len(packs)} bundles ({sum(1 for p in packs if p['priceUsd'])} priced) to {PACKS_FILE}.")


def sync_guild_rosters_comlink(units_by_id: dict[str, dict]) -> None:
    guild_id = os.environ.get("SWGOH_GUILD_ID", "").strip()
    comlink_url = os.environ.get("COMLINK_URL", "http://localhost:3000").strip()
    if not guild_id:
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
    print(f"[guild] Comlink resolved {len(members)} members.")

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
            compact_units.append({"base_id": def_id, "name": meta.get("name", def_id), "rarity": u.get("currentRarity", 0), "gear_level": u.get("currentTier", 1), "relic_tier": (u.get("relic") or {}).get("currentTier", 1), "combat_type": meta.get("combat_type", 1)})

        rosters[ally_code] = {"data": {"ally_code": ally_code, "name": p.get("name", f"Player {ally_code}"), "galactic_power": gp}, "units": compact_units}

    if rosters:
        GUILD_ROSTERS_FILE.write_text(json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "rosters": rosters}), encoding="utf-8")
        print(f"[guild] Saved {len(rosters)} guild rosters.")


def main() -> None:
    session = cffi_requests.Session(impersonate="chrome")
    loc = load_localization(session)
    units_by_id = load_units(session, loc)
    sync_packs_from_gamedata(session, loc, units_by_id)
    sync_guild_rosters_comlink(units_by_id)


if __name__ == "__main__":
    main()
