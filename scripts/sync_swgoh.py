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

CF_MARKERS = ("Just a moment...", "cf-browser-verification", "Attention Required!")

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

    def get(self, url: str) -> str | None:
        try:
            resp = self.session.get(url, timeout=20)
            if resp.status_code == 200 and not is_blocked(resp.text):
                return resp.text
        except Exception:
            pass
        return self._get_via_playwright(url)

    def _get_via_playwright(self, url: str) -> str | None:
        try:
            if self._page is None:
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

            self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self._page.wait_for_timeout(3500)
            content = self._page.content()
            if not is_blocked(content):
                return content
        except Exception:
            pass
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

    relic_match = re.search(r"relic\s*(?:level\s*)?(\d+)", text, re.I) or re.search(r"\bR(\d+)\b", text)
    if relic_match:
        return min(9, max(1, int(relic_match.group(1)))), None
    if star_match:
        return None, min(7, max(1, int(star_match.group(1))))
    return None, None


def sync_units(fetcher: Fetcher) -> tuple[dict[str, dict], dict[str, str]]:
    raw_list: list[dict] = []
    for endpoint in (
        "https://swgoh.gg/api/units/",
        "https://swgoh.gg/api/characters/",
        "https://swgoh.gg/api/ships/",
    ):
        text = fetcher.get(endpoint)
        if not text:
            continue
        try:
            parsed = json.loads(text)
            items = parsed if isinstance(parsed, list) else parsed.get("data", [])
            if isinstance(items, list) and items:
                raw_list.extend(items)
                if endpoint.endswith("/units/"):
                    break
        except Exception:
            continue

    if raw_list:
        minimal = []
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
    elif UNITS_FILE.exists():
        minimal = json.loads(UNITS_FILE.read_text(encoding="utf-8"))
    else:
        minimal = []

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


def sync_packs(fetcher: Fetcher, units_by_id: dict[str, dict], slug_to_id: dict[str, str]) -> None:
    html = fetcher.get("https://swgoh.gg/packs/")
    if not html:
        print("Warning: Could not fetch swgoh.gg/packs/; keeping existing packs.json.")
        return

    soup = BeautifulSoup(html, "html.parser")
    discovered: dict[str, dict] = {}

    for a in soup.select('a[href*="/packs/"]'):
        href = a.get("href") or ""
        m = re.search(r"/packs/([a-z0-9_-]+)/?", href, re.I)
        if not m:
            continue
        slug = m.group(1).lower()
        if slug in ("all", "lightspeed"):
            continue

        container = a.find_parent(["article", "li", "tr", "div"]) or a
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

    valid_packs = []
    for pack in list(discovered.values())[:24]:
        time.sleep(0.6)
        detail_html = fetcher.get(pack["url"])
        if not detail_html:
            continue

        detail_soup = BeautifulSoup(detail_html, "html.parser")
        page_text = " ".join(detail_soup.get_text(" ", strip=True).split())[:2500]
        page_relic, page_stars = parse_target(page_text, is_ship=False)

        units = []
        seen_ids = set()
        for link in detail_soup.select('a[href*="/characters/"], a[href*="/ships/"]'):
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
        print(f"Synced {len(valid_packs)} active packs.")
    else:
        print("Warning: Parsed 0 packs; keeping existing packs.json.")


def sync_guild_rosters(fetcher: Fetcher) -> None:
    guild_id = os.environ.get("SWGOH_GUILD_ID", "").strip()
    if not guild_id:
        return

    ally_codes: set[str] = set()
    for api_url in (
        f"https://swgoh.gg/api/guild-profile/{guild_id}/",
        f"https://swgoh.gg/api/guild/{guild_id}/",
    ):
        raw = fetcher.get(api_url)
        if not raw:
            continue
        try:
            data = json.loads(raw)
            for m in data.get("data", {}).get("members", []):
                if m.get("ally_code"):
                    ally_codes.add(str(m["ally_code"]))
            for p in data.get("players", []):
                code = (p.get("data") or p).get("ally_code")
                if code:
                    ally_codes.add(str(code))
            if ally_codes:
                break
        except Exception:
            pass

    if not ally_codes:
        guild_html = fetcher.get(f"https://swgoh.gg/g/{guild_id}/")
        if guild_html:
            ally_codes.update(re.findall(r"/p/(\d{9})/", guild_html))

    if not ally_codes:
        print(f"Warning: Could not resolve members for guild {guild_id}.")
        return

    rosters: dict[str, dict] = {}
    for code in sorted(ally_codes):
        time.sleep(0.5)
        raw = fetcher.get(f"https://swgoh.gg/api/player/{code}/")
        if not raw:
            continue
        try:
            p = json.loads(raw)
            info = p.get("data", p)
            compact_units = []
            for entry in p.get("units", []):
                d = entry.get("data", entry)
                compact_units.append(
                    {
                        "base_id": d.get("base_id"),
                        "name": d.get("name"),
                        "rarity": d.get("rarity"),
                        "gear_level": d.get("gear_level"),
                        "relic_tier": d.get("relic_tier"),
                        "combat_type": d.get("combat_type"),
                    }
                )
            rosters[code] = {
                "data": {
                    "ally_code": code,
                    "name": info.get("name", f"Player {code}"),
                    "galactic_power": info.get("galactic_power"),
                },
                "units": compact_units,
            }
        except Exception:
            continue

    if rosters:
        GUILD_ROSTERS_FILE.write_text(
            json.dumps({"updatedAt": datetime.now(timezone.utc).isoformat(), "rosters": rosters}),
            encoding="utf-8",
        )
        print(f"Synced {len(rosters)} guild rosters.")


def main() -> None:
    fetcher = Fetcher()
    try:
        units_by_id, slug_to_id = sync_units(fetcher)
        sync_packs(fetcher, units_by_id, slug_to_id)
        sync_guild_rosters(fetcher)
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()