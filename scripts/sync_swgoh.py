import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import brotli
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

PACKS_FILE = DATA_DIR / "packs.json"
UNITS_FILE = DATA_DIR / "units.json"
GUILD_ROSTERS_FILE = DATA_DIR / "guild_rosters.json"

GAMEDATA_BASE = "https://raw.githubusercontent.com/swgoh-utils/gamedata/main"

CF_MARKERS = (
    "Just a moment...",
    "cf-browser-verification",
    "Attention Required!",
    "Verify you are human",
    "Sorry, you have been blocked",
    "Enable JavaScript and cookies",
)

NON_UNIT_PACK_RE = re.compile(
    r"\b(?:crystals?|datacron|kyrotech|ability\s+mat|signal\s+(?:data|amplifier)|"
    r"relic\s+(?:ascension|amplifier)|gyrda|calendar|salvage|credit|droid\s+caller|"
    r"energy|mod\s+bundle|omega|zeta|omicron)\b",
    re.I,
)


def is_blocked(text: str | None) -> bool:
    if not text:
        return True
    return any(m in text for m in CF_MARKERS)


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def expand_bundle_tokens(text: str) -> list[str]:
    s = text.lower()
    s = re.sub(r"\blsb\b", "lightspeed bundle", s)
    s = re.sub(r"\blst\b", "lightspeed token", s)
    return [t for t in re.findall(r"[a-z0-9]+", s) if t not in ("the", "of", "and", "pack", "bundle")]


class Fetcher:
    def __init__(self) -> None:
        self.session = cffi_requests.Session(impersonate="chrome")
        self._pw = None
        self._browser = None
        self._page = None

    def get_raw_bytes(self, url: str) -> bytes | None:
        try:
            resp = self.session.get(url, timeout=30)
            if resp.status_code == 200:
                return resp.content
        except Exception as exc:
            print(f"[raw] error for {url}: {exc}")
        return None

    def get_html_playwright(self, url: str) -> str | None:
        try:
            from playwright.sync_api import sync_playwright

            if self._page is None:
                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch(headless=True)
                context = self._browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    )
                )
                self._page = context.new_page()

            self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            deadline = time.time() + 20.0
            while time.time() < deadline:
                html = self._page.content()
                if not is_blocked(html):
                    self._page.wait_for_timeout(1500)
                    content = self._page.content()
                    if not is_blocked(content):
                        print(f"[pw] ok title='{self._page.title()}' -> {url}")
                        return content
                self._page.wait_for_timeout(700)
            print(f"[pw] CF blocked title='{self._page.title()}' -> {url}")
        except Exception as exc:
            print(f"[pw] error for {url}: {exc}")
        return None

    def close(self) -> None:
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()


def fetch_gamedata_json(fetcher: Fetcher, filename: str):
    raw = fetcher.get_raw_bytes(f"{GAMEDATA_BASE}/{filename}")
    if not raw:
        return None
    try:
        if filename.endswith(".br"):
            raw = brotli.decompress(raw)
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        print(f"[gamedata] Failed parsing {filename}: {exc}")
        return None


def load_localization(fetcher: Fetcher) -> dict[str, str]:
    payload = fetch_gamedata_json(fetcher, "Loc_ENG_US.txt.json.br")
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


def load_units_from_gamedata(fetcher: Fetcher, loc: dict[str, str]) -> dict[str, dict]:
    payload = fetch_gamedata_json(fetcher, "units.json.br")
    items = (payload.get("data", payload) if isinstance(payload, dict) else payload) or []
    units_by_id: dict[str, dict] = {}
    minimal: list[dict] = []

    for u in items:
        if not isinstance(u, dict):
            continue
        base_id = (u.get("baseId") or u.get("id") or "").split(":")[0].upper()
        if not base_id or base_id in units_by_id:
            continue
        name_key = u.get("nameKey") or ""
        name = loc.get(name_key) or u.get("name") or base_id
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
        print(f"[units] Saved {len(minimal)} units from swgoh-utils/gamedata to {UNITS_FILE}.")
    elif UNITS_FILE.exists():
        cached = json.loads(UNITS_FILE.read_text(encoding="utf-8"))
        for rec in cached:
            units_by_id[rec["base_id"].upper()] = rec
        print(f"[units] Loaded {len(units_by_id)} cached units from {UNITS_FILE}.")

    return units_by_id


def normalize_gamedata_relic(val: int | None) -> int | None:
    if not isinstance(val, int) or val <= 0:
        return None
    # Comlink relicTier: 2 = R0, 3 = R1, ..., 11 = R9
    if val >= 3:
        return min(9, val - 2)
    return None


def extract_unit_upgrades_from_obj(
    obj,
    units_by_id: dict[str, dict],
    upgrade_defs: dict[str, dict],
    found: dict[str, dict],
    visited_refs: set[str],
) -> None:
    if isinstance(obj, list):
        for item in obj:
            extract_unit_upgrades_from_obj(item, units_by_id, upgrade_defs, found, visited_refs)
        return

    if not isinstance(obj, dict):
        return

    # Follow unitUpgrade references if present
    for ref_key in ("unitUpgradeId", "upgradeId"):
        ref_val = obj.get(ref_key)
        if isinstance(ref_val, str) and ref_val in upgrade_defs and ref_val not in visited_refs:
            visited_refs.add(ref_val)
            extract_unit_upgrades_from_obj(upgrade_defs[ref_val], units_by_id, upgrade_defs, found, visited_refs)

    # Check if this dict represents a unit or unit upgrade
    raw_unit = None
    for k in ("unitId", "baseId", "unitBaseId", "defId", "characterId", "id"):
        v = obj.get(k)
        if isinstance(v, str):
            cand = v.split(":")[0].upper()
            if cand in units_by_id:
                raw_unit = cand
                break
            if k == "id" and v in upgrade_defs and v not in visited_refs:
                visited_refs.add(v)
                extract_unit_upgrades_from_obj(upgrade_defs[v], units_by_id, upgrade_defs, found, visited_refs)

    if raw_unit:
        meta = units_by_id[raw_unit]
        is_ship = meta.get("combat_type") == 2
        rarity = obj.get("rarity") or obj.get("currentRarity") or obj.get("starLevel")
        relic_val = obj.get("relicTier")
        if relic_val is None and isinstance(obj.get("relic"), dict):
            relic_val = obj["relic"].get("currentTier")
        target_relic = None if is_ship else normalize_gamedata_relic(relic_val)
        target_stars = rarity if (is_ship or (not target_relic and isinstance(rarity, int))) else None

        existing = found.get(raw_unit)
        if not existing:
            found[raw_unit] = {
                "baseId": raw_unit,
                "name": meta["name"],
                "isShip": is_ship,
                "targetRelic": target_relic,
                "targetStars": target_stars,
            }
        else:
            if target_relic and (not existing["targetRelic"] or target_relic > existing["targetRelic"]):
                existing["targetRelic"] = target_relic
            if target_stars and (not existing["targetStars"] or target_stars > existing["targetStars"]):
                existing["targetStars"] = target_stars

    for v in obj.values():
        if isinstance(v, (dict, list)):
            extract_unit_upgrades_from_obj(v, units_by_id, upgrade_defs, found, visited_refs)


def build_gamedata_bundles(fetcher: Fetcher, loc: dict[str, str], units_by_id: dict[str, dict]) -> list[dict]:
    upgrade_payload = fetch_gamedata_json(fetcher, "unitUpgrade.json")
    upgrade_items = (upgrade_payload.get("data", upgrade_payload) if isinstance(upgrade_payload, dict) else upgrade_payload) or []
    upgrade_defs: dict[str, dict] = {}
    for item in upgrade_items:
        if isinstance(item, dict) and item.get("id"):
            upgrade_defs[item["id"]] = item

    bundles: list[dict] = []
    for fname in ("galacticBundle.json", "powerUpBundle.json"):
        payload = fetch_gamedata_json(fetcher, fname)
        if not payload:
            continue
        items = (payload.get("data", payload) if isinstance(payload, dict) else payload) or []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            bid = str(entry.get("id") or "")
            titles = []
            for key_field in ("nameKey", "titleKey", "primaryTextKey", "bannerTextKey"):
                kv = entry.get(key_field)
                if isinstance(kv, str) and kv in loc:
                    titles.append(loc[kv])
            # Also inspect nested loc keys inside tabs/elements
            for k, v in entry.items():
                if isinstance(v, str) and k.endswith("Key") and v in loc and "desc" not in k.lower():
                    titles.append(loc[v])

            found_units: dict[str, dict] = {}
            extract_unit_upgrades_from_obj(entry, units_by_id, upgrade_defs, found_units, set())
            if not found_units:
                continue

            display_title = titles[0] if titles else bid
            bundles.append(
                {
                    "id": bid,
                    "titles": list(dict.fromkeys([display_title, bid, *titles])),
                    "tokens": set(expand_bundle_tokens(" ".join([display_title, bid, *titles]))),
                    "units": list(found_units.values()),
                }
            )

    print(f"[gamedata] Indexed {len(bundles)} unit-bearing bundle definitions.")
    return bundles


def find_pack_card_container(anchor):
    best = anchor
    for parent in anchor.parents:
        if parent.name in ("body", "html", "main"):
            break
        pack_links = {
            m.group(1).lower()
            for x in parent.select('a[href*="/packs/"]')
            if (m := re.search(r"/packs/([a-z0-9_-]+)/?", x.get("href") or "", re.I))
            and m.group(1).lower() not in ("all", "lightspeed")
        }
        if len(pack_links) > 1:
            break
        best = parent
        text = parent.get_text(" ", strip=True)
        if re.search(r"\$\s*\d+", text) or re.search(r"\b(?:Ends|Starts)\s+in\b", text, re.I):
            return parent
    return best


def match_pack_to_gamedata(pack: dict, gd_bundles: list[dict]) -> dict | None:
    p_tokens = set(expand_bundle_tokens(f"{pack['name']} {pack['id']}"))
    if not p_tokens:
        return None

    roman_tokens = {t for t in p_tokens if t in ("i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5")}
    best_score = 0.0
    best_bundle = None

    for b in gd_bundles:
        b_tokens = b["tokens"]
        if not b_tokens:
            continue
        b_roman = {t for t in b_tokens if t in ("i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5")}
        if roman_tokens and b_roman and roman_tokens != b_roman:
            continue

        overlap = len(p_tokens & b_tokens)
        if overlap == 0:
            continue
        score = overlap / max(1, len(p_tokens | b_tokens))
        if norm(pack["name"]) in norm(" ".join(b["titles"])):
            score += 0.5
        if score > best_score:
            best_score = score
            best_bundle = b

    return best_bundle if best_score >= 0.4 else None


def sync_packs(fetcher: Fetcher, loc: dict[str, str], units_by_id: dict[str, dict]) -> None:
    gd_bundles = build_gamedata_bundles(fetcher, loc, units_by_id)

    html = fetcher.get_html_playwright("https://swgoh.gg/packs/")
    if not html:
        print("[packs] Warning: Could not fetch swgoh.gg/packs/.")
        return

    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one("main") or soup
    discovered: dict[str, dict] = {}

    for a in root.select('a[href*="/packs/"]'):
        href = a.get("href") or ""
        m = re.search(r"/packs/([a-z0-9_-]+)/?", href, re.I)
        if not m:
            continue
        slug = m.group(1).lower()
        if slug in ("all", "lightspeed"):
            continue

        container = find_pack_card_container(a)
        full_text = " ".join(container.get_text(" ", strip=True).split())
        if re.search(r"\b(?:starts in|ended)\b", full_text, re.I):
            continue

        price_match = re.search(r"\$\s*(\d+(?:\.\d{1,2})?)", full_text)
        if not price_match:
            continue
        price_usd = float(price_match.group(1))
        if price_usd <= 0:
            continue

        heading = a.select_one("h2, h3, h4, .title, strong")
        raw_title = " ".join((heading or a).get_text(" ", strip=True).split())
        title = raw_title if 2 < len(raw_title) < 90 else slug.replace("_", " ").replace("-", " ").title()
        if NON_UNIT_PACK_RE.search(title) and not re.search(r"lightspeed|lsb", title, re.I):
            continue

        full_url = href if href.startswith("http") else f"https://swgoh.gg{'' if href.startswith('/') else '/'}{href}"
        if slug not in discovered:
            discovered[slug] = {
                "id": slug,
                "name": title,
                "priceUsd": price_usd,
                "summary": full_text[:140],
                "url": full_url,
                "units": [],
            }

    print(f"[packs] Active $-priced candidate packs on /packs/: {len(discovered)}")

    valid_packs = []
    for pack in discovered.values():
        matched = match_pack_to_gamedata(pack, gd_bundles)
        if not matched:
            print(f"[packs] Unmatched active pack: {pack['name']} (${pack['priceUsd']})")
            continue

        # Fallback: if summary explicitly states Relic tier and gamedata entry lacked relicTier
        relic_hint = re.search(r"relic\s*(?:level|tier)?\s*(\d+)", pack["summary"], re.I)
        hint_relic = min(9, max(1, int(relic_hint.group(1)))) if relic_hint else None

        units = []
        for u in matched["units"]:
            u_copy = dict(u)
            if not u_copy["isShip"] and not u_copy["targetRelic"] and not u_copy["targetStars"]:
                u_copy["targetRelic"] = hint_relic or 5
            elif u_copy["isShip"] and not u_copy["targetStars"]:
                u_copy["targetStars"] = 7
            units.append(u_copy)

        pack["units"] = units
        valid_packs.append(pack)
        print(f"[packs] Matched '{pack['name']}' (${pack['priceUsd']}) -> {len(units)} units via gamedata '{matched['id']}'")

    if valid_packs:
        PACKS_FILE.write_text(
            json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "packs": valid_packs}, indent=2),
            encoding="utf-8",
        )
        print(f"[packs] Saved {len(valid_packs)} active packs to {PACKS_FILE}.")
    else:
        print("[packs] Warning: Matched 0 active packs.")


def sync_guild_rosters_comlink(units_by_id: dict[str, dict]) -> None:
    guild_id = os.environ.get("SWGOH_GUILD_ID", "").strip()
    comlink_url = os.environ.get("COMLINK_URL", "http://localhost:3000").strip()
    if not guild_id:
        print("[guild] SWGOH_GUILD_ID not set; skipping guild roster sync.")
        return

    try:
        from swgoh_comlink import SwgohComlink
    except ImportError as exc:
        print(f"[guild] swgoh_comlink not installed: {exc}")
        return

    comlink = SwgohComlink(url=comlink_url)
    for _ in range(15):
        try:
            if comlink.get_readyz():
                break
        except Exception:
            time.sleep(1)

    try:
        guild = comlink.get_guild(guild_id=guild_id)
    except Exception as exc:
        print(f"[guild] Comlink get_guild failed for {guild_id}: {exc}")
        return

    members = guild.get("member") or guild.get("guild", {}).get("member") or []
    print(f"[guild] Comlink resolved {len(members)} members for guild {guild_id}.")

    rosters: dict[str, dict] = {}
    for m in members:
        player_id = m.get("playerId")
        if not player_id:
            continue
        try:
            p = comlink.get_player(player_id=player_id)
        except Exception as exc:
            print(f"[guild] Failed player {player_id}: {exc}")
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
            relic_tier = (u.get("relic") or {}).get("currentTier", 1)
            compact_units.append(
                {
                    "base_id": def_id,
                    "name": meta.get("name", def_id),
                    "rarity": u.get("currentRarity", 0),
                    "gear_level": u.get("currentTier", 1),
                    "relic_tier": relic_tier,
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
    fetcher = Fetcher()
    try:
        loc = load_localization(fetcher)
        units_by_id = load_units_from_gamedata(fetcher, loc)
        sync_packs(fetcher, loc, units_by_id)
        sync_guild_rosters_comlink(units_by_id)
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()
