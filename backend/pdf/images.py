"""
Destination photo lookup for itinerary PDFs.

Searches Wikimedia Commons (free media library) for each itinerary query, keeps only files whose
licence allows commercial use with attribution (CC BY, CC BY-SA, CC0, public domain), downloads a
1280px version into a local cache and records the credit line that the PDF prints.

Results are cached per query, so a repeat PDF does not hit the network again.
Any network failure returns no photos and the PDF still renders (navy panels instead).
"""

import hashlib
import json
import logging
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from backend.config import STORAGE_DIR

logger = logging.getLogger(__name__)

CACHE_DIR = STORAGE_DIR / "pdf_images"
FILES_DIR = CACHE_DIR / "files"
INDEX_FILE = CACHE_DIR / "query_index.json"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
# Generic client identification only; no customer or staff details are sent.
USER_AGENT = "RomfordHolidaysItineraryPDF/1.0 (itinerary photo lookup)"
TIMEOUT = 15
# Commons only serves a fixed set of thumbnail widths without throttling; 1280 is one of them.
THUMB_WIDTH = 1280
MIN_WIDTH = 1000  # px; smaller images look soft on an A4 page
RETRIES_ON_429 = 2
PAUSE_BETWEEN_DOWNLOADS = 0.7  # seconds

_ALLOWED_LICENCE = re.compile(r"^(CC BY(-SA)?(\s\d\.\d)?|CC0|Public domain|PD)\b", re.IGNORECASE)


@dataclass
class Photo:
    path: str
    title: str
    artist: str
    licence: str
    query: str

    @property
    def credit(self) -> str:
        who = f": {self.artist}" if self.artist else ""
        lic = f" ({self.licence})" if self.licence else ""
        return f"{self.title}{who}{lic}"


def normalize(text: str) -> str:
    """Lowercase and strip accents so 'Kolë' matches 'kole' and 'Shkodër' matches 'shkoder'."""
    folded = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()


def mentions(terms: Sequence[str], text: str) -> bool:
    """True when any term appears in the text as a whole word or phrase (accent-insensitive)."""
    haystack = normalize(text)
    return any(
        re.search(r"\b" + re.escape(normalize(t).strip()) + r"\b", haystack)
        for t in terms
        if t and t.strip()
    )


def _is_allowed_licence(licence: str) -> bool:
    lic = (licence or "").strip()
    if not lic or re.search(r"\b(NC|ND)\b", lic, re.IGNORECASE):
        return False  # non-commercial or no-derivatives licences are not usable in a sold itinerary
    return bool(_ALLOWED_LICENCE.match(lic))


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:80]


def _load_index() -> Dict[str, List[dict]]:
    if INDEX_FILE.exists():
        try:
            return json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def _save_index(index: Dict[str, List[dict]]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")


def _get(url: str, params: Optional[dict] = None) -> bytes:
    """GET via urllib: Commons rejects some third-party HTTP client signatures."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(RETRIES_ON_429 + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == RETRIES_ON_429:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            wait = int(retry_after) if retry_after and retry_after.isdigit() else 2 * (attempt + 1)
            time.sleep(min(wait, 10))
    raise RuntimeError("unreachable")


def _search_commons(query: str, limit: int = 20) -> List[str]:
    data = json.loads(_get(COMMONS_API, {
        "action": "query",
        "list": "search",
        "srnamespace": 6,
        "srsearch": f"{query} filetype:bitmap",
        "srlimit": limit,
        "format": "json",
    }))
    return [item["title"] for item in data.get("query", {}).get("search", [])]


def _file_info(titles: List[str]) -> List[dict]:
    if not titles:
        return []
    data = json.loads(_get(COMMONS_API, {
        "action": "query",
        "titles": "|".join(titles),
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|size|mime",
        "iiurlwidth": THUMB_WIDTH,
        "format": "json",
    }))
    return list(data.get("query", {}).get("pages", {}).values())


def _download(url: str, title: str) -> Optional[Path]:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    suffix = ".png" if url.lower().endswith(".png") else ".jpg"
    target = FILES_DIR / f"{hashlib.sha1(title.encode('utf-8')).hexdigest()}{suffix}"
    if target.exists():
        return target
    target.write_bytes(_get(url))
    return target


def _title_matches(title: str, subject: Sequence[str], place: Sequence[str]) -> bool:
    """
    Keep a search result only when its title is clearly about the requested thing:
      * the place AND at least one subject word ("View from Rozafa Castle, Shkoder"), or
      * at least two distinct subject words ("Wat Benchamabophit (Marble Temple)").
    With no subject words, the place alone must be mentioned ("Budva, stari grad").
    """
    subject_hits = {term for term in subject if mentions([term], title)}
    place_hit = mentions(place, title) if place else False
    if not subject:
        return place_hit or not place
    return (place_hit and len(subject_hits) >= 1) or len(subject_hits) >= 2


def _resolve_query(query: str, want: int, subject: Sequence[str], place: Sequence[str]) -> List[dict]:
    """Return up to `want` usable photo records for one query (live lookup)."""
    usable: List[dict] = []
    titles = [t for t in _search_commons(query) if _title_matches(t.replace("File:", ""), subject, place)]
    for page in _file_info(titles[:10]):
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime", "") not in ("image/jpeg", "image/png"):
            continue
        if (info.get("thumbwidth") or 0) < MIN_WIDTH or not info.get("thumburl"):
            continue
        meta = info.get("extmetadata") or {}
        licence = (meta.get("LicenseShortName") or {}).get("value", "")
        if not _is_allowed_licence(licence):
            continue
        title = page.get("title", "").replace("File:", "").rsplit(".", 1)[0].replace("_", " ")
        file_path = _download(info["thumburl"], page["title"])
        time.sleep(PAUSE_BETWEEN_DOWNLOADS)  # be gentle with the image servers
        if not file_path:
            continue
        usable.append(asdict(Photo(
            path=str(file_path),
            title=title[:70],
            artist=_strip_html((meta.get("Artist") or {}).get("value", "")),
            licence=licence,
            query=query,
        )))
        if len(usable) >= want:
            break
    return usable


def find_photos(
    requests: Sequence[Tuple[str, Sequence[str], Sequence[str]]],
    want_per_query: int = 1,
) -> Dict[str, List[Photo]]:
    """
    Look up photos for (query, subject_words, place_words) requests; map each query to its usable photos.
    Cached lookups are served from disk; a query that cannot be fetched maps to an empty list.
    """
    index = _load_index()
    results: Dict[str, List[Photo]] = {}
    changed = False

    for query, subject, place in requests:
        if not query.strip():
            continue
        key = "|".join([
            query.strip().lower(),
            ",".join(sorted(normalize(t) for t in subject)),
            ",".join(sorted(normalize(t) for t in place)),
        ])
        cached = index.get(key)
        if cached is not None and all(Path(r["path"]).exists() for r in cached):
            results[query] = [Photo(**r) for r in cached]
            continue
        try:
            found = _resolve_query(query, want_per_query, subject, place)
        except Exception as exc:  # network or API problems must never break PDF generation
            logger.warning("Photo lookup skipped for %r: %s", query, exc)
            results[query] = []
            continue
        index[key] = found
        changed = True
        results[query] = [Photo(**r) for r in found]

    if changed:
        _save_index(index)
    return results
