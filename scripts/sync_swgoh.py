import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

PACKS_FILE = DATA_DIR / "packs.json"
UNITS_FILE = DATA_DIR / "units.json"
GUILD_ROSTERS_FILE = DATA_DIR / "guild_rosters.json"

CF_MARKERS = (
    "Just a moment...",
    "cf-browser-verification",
    "Attention Required!",
    "Verify you are human",
    "Sorry, you have been blocked",
    "Enable JavaScript and cookies",
)

ALIAS_TO_BASE_ID = {
    "ARCTROOPER": "ARCTROOPER501ST",
    "ARC_TROOPER": "ARCTROOPER501ST",
    "BTLBYWING": "YWINGCLONEWARS",
    "BTLBYWINGSTARFIGHTER": "YWINGCLONEWARS",
    "BTL_B_YWING": "YWINGCLONEWARS",
    "BATCHER": "BATCHERS3",
    "OMEGAFUGITIVE": "OMEGAS3",
    "HUNTERMERCENARY": "HUNTERS3",
    "WRECKERMERCENARY": "WRECKERS3",
    "CROSSHAIRSCARRED": "CROSSHAIRS3",
}


def is_blocked(text: str | None) -> bool:
    if not text:
        return True
    return any(m in text for m in CF_MARKERS)


class Fetcher:
    def __init__(self) -> None:
        self.session = cffi_requests.Session(impersonate="chrome")
        self._pw = None
        self._browser = None
        self._page = None
        self._page_cache: dict[str, str] = {}

    def get(self, url: str, expect_json: bool = False) -> str | None:
        if url in self._page_cache:
            return self._page_cache[url]

        try:
            resp = self.session.get(url, timeout=20)
            if resp.status_code == 200 and not is_blocked(resp.text):
                if not expect_json or resp.text.lstrip().startswith(("{", "[")):
                    return resp.text
        except Exception:
            pass

        return self._get_via_playwright(url, expect_json=expect_json)

    def _ensure_browser(self) -> None:
        if self._page is not None:
            return
        from playwright.sync_api import sync_playwright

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

    def _wait_clear_cf(self, max_wait_s: float = 20.0) -> bool:
        deadline = time.time() + max_wait_s
        while time.time() < deadline:
            html = self._page.content()
            if not is_blocked(html):
                return True
            self._page.wait_for_timeout(700)
        return not is_blocked(self._page.content())

    def _get_via_playwright(self, url: str, expect_json: bool = False) -> str | None:
        try:
            self._ensure_browser()
            self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            if not self._wait_clear_cf():
                print(f"[pw] CF blocked title='{self._page.title()}' -> {url}")
                return None

            if expect_json:
                raw_text = self._page.inner_text("body")
                if raw_text and raw_text.lstrip().startswith(("{", "[")):
                    self._page_cache[url] = raw_text
                    return raw_text
                return None

            self._page.wait_for_timeout(1500)
            content = self._page.content()
            if not is_blocked(content):
                print(f"[pw] ok title='{self._page.title()}' -> {url}")
                self._page_cache[url] = content
                return content
            return None
        except Exception as exc:
            print(f"[pw] error for {url}: {exc}")
            return None

    def close(self) -> None:
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse_target(text: str, is_ship: bool = False) -> tuple[int | None, int | None]:
    star_match = re.search(r"(\d+)\s*(?:★|☆|star)", text, re.I)
    if is_ship:
        stars = min(7, max(1, int(star_match.group(1)))) if star_match else 7
        return None, stars

    relic_match = re.search(r"relic\s*(?:level|tier)?\s*(\d+)", text, re.I) or re.search(r"\bR(\d+)\b", text)
    if relic_match:
        return min(9, max(1, int(relic_match.group(1)))), None
    if star_match:
        return None, min(7, max(1, int(star_match.group(1))))
    return None, None


def sync_units(fetcher: Fetcher) -> tuple[dict[str, dict], dict[str, str]]:
    minimal = []
    # Reuse cached units.json if updated within 24 hours to avoid extra requests
    if UNITS_FILE.exists():
        age_s = time.time() - UNITS_FILE.stat().st_mtime
        if age_s < 86400:
            minimal = json.loads(UNITS_FILE.read_text(encoding="utf-8"))
            print(f"[units] Using fresh {len(minimal)} units from {UNITS_FILE}.")

    if not minimal:
        raw_list: list[dict] = []
        for endpoint in (
            "https://swgoh.gg/api/units/",
            "https://swgoh.gg/api/characters/",
            "https://swgoh.gg/api/ships/",
        ):
            text = fetcher.get(endpoint, expect_json=True)
            if not text:
                continue
            try:
                parsed = json.loads(text)
                items = parsed if isinstance(parsed, list) else parsed.get("data", [])
                if isinstance(items, list) and items:
                    raw_list.extend(items)
                    if endpoint.endswith("/units/"):
                        break
            except Exception as exc:
                print(f"[units] JSON parse failed for {endpoint}: {exc}")

        if raw_list:
            seen = set()
            for u in raw_list:
                base_id = (u.get("base_id") or u.get("defId") or "").upper()
                if not base_id or base_id in seen:
                    continue
                seen.add(base_id)
                url = u.get("url", "")
                combat_type = u.get("combat_type") or (2 if "/ships/" in url else 1)
                minimal.append(
                    {
                        "base_id": base_id,
                        "name": u.get("name", base_id),
                        "url": url,
                        "combat_type": combat_type,
                    }
                )
            UNITS_FILE.write_text(json.dumps(minimal, indent=2), encoding="utf-8")
            print(f"[units] Saved {len(minimal)} units to {UNITS_FILE}.")
        elif UNITS_FILE.exists():
            minimal = json.loads(UNITS_FILE.read_text(encoding="utf-8"))

    units_by_id: dict[str, dict] = {}
    slug_to_id: dict[str, str] = {}
    for u in minimal:
        base_id = u["base_id"].upper()
        units_by_id[base_id] = u
        m = re.search(r"/(?:characters|ships)/([^/?#]+)", u.get("url", ""), re.I)
        if m:
            slug_to_id[m.group(1).lower()] = base_id

    return units_by_id, slug_to_id


def resolve_base_id(raw_slug: str, link_text: str, units_by_id: dict[str, dict], slug_to_id: dict[str, str]) -> str:
    clean = raw_slug.lower()
    if clean in slug_to_id:
        return slug_to_id[clean]

    norm_slug = norm(clean)
    if norm_slug.upper() in ALIAS_TO_BASE_ID:
        return ALIAS_TO_BASE_ID[norm_slug.upper()]

    norm_text = norm(link_text)
    for base_id, u in units_by_id.items():
        u_name = norm(u.get("name", ""))
        if base_id.lower() == norm_slug or u_name == norm_slug or (norm_text and u_name == norm_text):
            return base_id

    return norm_slug.upper()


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


def sync_packs(fetcher: Fetcher, units_by_id: dict[str, dict], slug_to_id: dict[str, str]) -> None:
    html = fetcher.get("https://swgoh.gg/packs/")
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
        price_usd = float(price_match.group(1)) if price_match else None

        heading = a.select_one("h2, h3, h4, .title, strong")
        raw_title = " ".join((heading or a).get_text(" ", strip=True).split())
        title = raw_title if 2 < len(raw_title) < 90 else slug.replace("_", " ").replace("-", " ").title()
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

    candidates = sorted(
        discovered.values(),
        key=lambda p: (
            0 if p["priceUsd"] else 1,
            0 if re.search(r"lightspeed|lsb|bundle", p["name"] + p["id"], re.I) else 1,
        ),
    )
    print(f"[packs] Discovered {len(candidates)} candidate packs on /packs/.")

    valid_packs = []
    for pack in candidates[:35]:
        time.sleep(1.0)
        detail_html = fetcher.get(pack["url"])
        if not detail_html:
            continue

        detail_soup = BeautifulSoup(detail_html, "html.parser")
        detail_main = detail_soup.select_one("main") or detail_soup
        page_text = " ".join(detail_main.get_text(" ", strip=True).split())[:3500]

        if re.search(r"\b(?:starts in|ended)\b", page_text[:600], re.I):
            continue

        if not pack["priceUsd"]:
            pm = re.search(r"Price:\s*\$\s*(\d+(?:\.\d{1,2})?)", page_text, re.I) or re.search(
                r"\$\s*(\d+(?:\.\d{1,2})?)", page_text[:800]
            )
            if pm:
                pack["priceUsd"] = float(pm.group(1))

        if not pack["priceUsd"] or pack["priceUsd"] <= 0:
            continue

        page_relic, page_stars = parse_target(page_text, is_ship=False)

        units = []
        seen_ids = set()
        for link in detail_main.select('a[href*="/characters/"], a[href*="/ships/"]'):
            u_href = link.get("href") or ""
            sm = re.search(r"/(characters|ships)/([^/?#]+)", u_href, re.I)
            if not sm:
                continue

            is_ship = sm.group(1).lower() == "ships"
            raw_slug = sm.group(2)
            link_text = " ".join(link.get_text(" ", strip=True).split())
            base_id = resolve_base_id(raw_slug, link_text, units_by_id, slug_to_id)
            if base_id in seen_ids:
                continue

            unit_meta = units_by_id.get(base_id, {})
            if unit_meta.get("combat_type") == 2:
                is_ship = True

            row = link.find_parent(["tr", "li", "div"]) or link
            row_text = " ".join(row.get_text(" ", strip=True).split())
            row_relic, row_stars = parse_target(row_text, is_ship=is_ship)

            if is_ship:
                target_relic = None
                target_stars = row_stars or page_stars or 7
            else:
                target_relic = row_relic or (None if row_stars else (page_relic or 5))
                target_stars = row_stars or (None if target_relic else page_stars)

            seen_ids.add(base_id)
            units.append(
                {
                    "baseId": base_id,
                    "name": unit_meta.get("name") or link_text or raw_slug.replace("-", " ").title(),
                    "isShip": is_ship,
                    "targetRelic": target_relic,
                    "targetStars": target_stars,
                }
            )

        if units:
            pack["units"] = units
            valid_packs.append(pack)

    if valid_packs:
        payload = {
            "updatedAt": datetime.now(timezone.utc).isoformat(),
            "packs": valid_packs,
        }
        PACKS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"[packs] Saved {len(valid_packs)} active packs to {PACKS_FILE}.")
    else:
        print("[packs] Warning: Parsed 0 active packs with units.")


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

    # Wait briefly for Comlink service container readiness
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
        # Fetch packs first while Playwright session is fresh
        units_by_id, slug_to_id = sync_units(fetcher)
        sync_packs(fetcher, units_by_id, slug_to_id)
        sync_guild_rosters_comlink(units_by_id)
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()
