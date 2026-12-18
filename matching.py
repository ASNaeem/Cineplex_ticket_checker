"""Movie title matching shared by the checker and the Telegram bot."""
import re
from datetime import date
from difflib import SequenceMatcher
from typing import Dict, List

from cineplex_api import localized


def normalize_title(t: str) -> str:
    """Lowercase and drop spaces/punctuation, keeping letters of any script (titles also come in Bangla)."""
    return re.sub(r'[\W_]', '', str(t)).lower()


def is_movie_match(movie_title: str, target_movies: list) -> bool:
    if not target_movies or "ALL" in [m.upper() for m in target_movies]:
        return True
    norm_title = normalize_title(movie_title)
    if not norm_title:
        return False
    for target in target_movies:
        norm_target = normalize_title(target)
        if norm_target and (norm_target in norm_title or norm_title in norm_target):
            return True
    return False


def movie_titles(movie: dict) -> list:
    return [t for t in (localized(movie.get("title"), "en"), localized(movie.get("title"), "bn"), movie.get("slug", "")) if t]


def movie_matches(movie: dict, target: str) -> bool:
    return any(is_movie_match(t, [target]) for t in movie_titles(movie))


def matching_movies(movies: List[dict], target: str) -> List[dict]:
    """Movies whose English/Bangla title or slug matches one target name."""
    return [m for m in movies if movie_matches(m, target)]


def suggest_movies(movies: List[dict], target: str, limit: int = 3, cutoff: float = 0.6) -> List[dict]:
    """Closest titles for a target that matched nothing (catches typos like 'Avangers')."""
    norm_target = normalize_title(target)
    if not norm_target:
        return []
    scored = []
    for m in movies:
        best = 0.0
        for title in movie_titles(m):
            norm = normalize_title(title)
            if not norm:
                continue
            # Compare with the whole title and with its start, so partial names still score well.
            best = max(best,
                       SequenceMatcher(None, norm_target, norm).ratio(),
                       SequenceMatcher(None, norm_target, norm[:len(norm_target)]).ratio())
        if best >= cutoff:
            scored.append((best, m))
    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored[:limit]]


def is_location_match(venue: dict, target_locations: list) -> bool:
    """Match a venue by English/Bangla name, slug, short code or the old cineplexbd location id."""
    if not target_locations or "ALL" in [str(l).upper() for l in target_locations]:
        return True
    names = [localized(venue.get("name"), "en"), localized(venue.get("name"), "bn"), venue.get("slug", "")]
    names = [n.lower() for n in names if n]
    ids = {str(venue.get("shortCode", "")).lower(), str(venue.get("cineplexbdLocationId", "")).lower()}
    for target in target_locations:
        target_str = str(target).strip().lower()
        if not target_str:
            continue
        if target_str in ids or any(target_str in n for n in names):
            return True
    return False


def is_bookable(show: dict) -> bool:
    return str(show.get("status", "")).lower() == "selling" and int(show.get("availableSeats") or 0) > 0


def shows_on_sale_by_movie(shows: List[dict]) -> Dict[str, int]:
    """Number of shows on sale with seats left, per movie id."""
    counts: Dict[str, int] = {}
    for s in shows:
        if is_bookable(s):
            counts[s.get("movieId")] = counts.get(s.get("movieId"), 0) + 1
    return counts


def release_date(movie: dict):
    try:
        return date.fromisoformat(str(movie.get("localReleaseDate") or movie.get("releaseDate") or "")[:10])
    except ValueError:
        return None


def is_coming_soon(movie: dict, today: date) -> bool:
    d = release_date(movie)
    if d is not None:
        return d >= today
    return str(movie.get("releaseClassification", "")).lower() == "comingsoon"


def sale_by_date(shows: List[dict], venues: Dict[str, dict], movie_id: str,
                 target_locations: list = None) -> Dict[str, dict]:
    """For one movie: {date: {"shows": n, "branches": {venue ids}}} of bookable shows at matching branches."""
    out: Dict[str, dict] = {}
    for s in shows:
        if s.get("movieId") != movie_id or not is_bookable(s):
            continue
        venue = venues.get(s.get("venueId")) or {}
        if venues and not is_location_match(venue, target_locations or ["ALL"]):
            continue
        day = out.setdefault(s.get("date") or "", {"shows": 0, "branches": set()})
        day["shows"] += 1
        day["branches"].add(s.get("venueId"))
    out.pop("", None)
    return out


def format_dates(isos) -> str:
    """'18, 19, 20 Dec' or '30, 31 Dec, 1 Jan' (sorted)."""
    days = sorted({date.fromisoformat(d) for d in isos})
    parts, current = [], []
    for i, d in enumerate(days):
        current.append(str(d.day))
        if i == len(days) - 1 or (days[i + 1].month, days[i + 1].year) != (d.month, d.year):
            parts.append(", ".join(current) + " " + d.strftime("%b"))
            current = []
    return ", ".join(parts)
