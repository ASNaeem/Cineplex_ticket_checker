"""Reads showtimes from Star Cineplex (starcineplex.com).

The site moved from ticket.cineplexbd.com to starcineplex.com, which is backed by
the api.kichole.com platform. Showtimes are public: no login or AUTH_TOKEN is
needed. The site only serves its API to a real browser session, so this client
loads the public showtimes page in Playwright and reads the venue, movie and
show data that the page itself requests.
"""
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

SITE_URL = "https://starcineplex.com"
SHOWTIMES_URL = f"{SITE_URL}/showtimes"
API_HOST = "api.kichole.com"

ENDPOINTS = {
    "venues": "/catalog/api/venues",
    "movies": "/catalog/api/movies",
    "shows": "/inventory/api/shows",
}


@dataclass
class Snapshot:
    """One read of the site's catalog: venues and movies by id, plus every listed show."""
    venues: Dict[str, dict] = field(default_factory=dict)
    movies: Dict[str, dict] = field(default_factory=dict)
    shows: List[dict] = field(default_factory=list)


def localized(value, lang: str = "en") -> str:
    """Titles and names are {"en": ..., "bn": ...} objects; return one as text."""
    if isinstance(value, dict):
        return value.get(lang) or value.get("en") or next(iter(value.values()), "") or ""
    return str(value or "")


class StarCineplexClient:
    def __init__(self, page, timeout_ms: int = 45000):
        self.page = page
        self.timeout_ms = timeout_ms

    def _matches(self, response, path: str) -> bool:
        url = response.url.split("?", 1)[0]
        return API_HOST in url and url.endswith(path) and response.request.method == "GET"

    def fetch(self) -> Optional[Snapshot]:
        """Load the showtimes page and return what it fetched, or None on failure."""
        captured: Dict[str, object] = {}

        def on_response(response):
            for key, path in ENDPOINTS.items():
                if key not in captured and self._matches(response, path):
                    try:
                        if response.ok:
                            captured[key] = response.json()
                        else:
                            print(f"⚠️ {path} returned HTTP {response.status}")
                    except Exception as e:
                        print(f"⚠️ Could not read {path}: {e}")

        self.page.on("response", on_response)
        try:
            # The shows list is the last and largest request; wait for it explicitly.
            with self.page.expect_response(lambda r: self._matches(r, ENDPOINTS["shows"]),
                                           timeout=self.timeout_ms):
                self.page.goto(SHOWTIMES_URL, wait_until="domcontentloaded", timeout=self.timeout_ms)
            # Give the other handlers a moment to finish reading their bodies.
            deadline_ms = 10000
            while len(captured) < len(ENDPOINTS) and deadline_ms > 0:
                self.page.wait_for_timeout(250)
                deadline_ms -= 250
        except Exception as e:
            print(f"⚠️ Loading {SHOWTIMES_URL} failed: {e}")
        finally:
            self.page.remove_listener("response", on_response)

        missing = [k for k in ENDPOINTS if not isinstance(captured.get(k), list)]
        if missing:
            print(f"⚠️ Did not receive: {', '.join(missing)}")
            return None

        return Snapshot(
            venues={v["id"]: v for v in captured["venues"]},
            movies={m["id"]: m for m in captured["movies"]},
            shows=list(captured["shows"]),
        )
