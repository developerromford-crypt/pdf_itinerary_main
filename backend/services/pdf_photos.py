"""The pictures of an itinerary's PDF.

Each version remembers which picture was printed in every slot (snapshot_json["photo_plan"]), so the editor can
show them and staff can replace any of them. A plan entry is {"photo_id", "caption", "credit"} or None (no picture).
The picture bytes are kept in the database (pdf_photos), so they survive on any server instance.
"""
import io
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageStat
from sqlalchemy.orm import Session, defer

from backend.models import ImageAsset, ItineraryVersion, PdfPhoto
from backend.services import image_library as lib

logger = logging.getLogger(__name__)


def store_photo(db: Session, itinerary_id: int, raw: bytes) -> PdfPhoto:
    """Save a picture for this itinerary (the same picture is kept once). Raises lib.ImageError."""
    processed = lib.process_image(raw)
    row = (db.query(PdfPhoto).options(defer(PdfPhoto.content), defer(PdfPhoto.thumb))
           .filter(PdfPhoto.itinerary_id == itinerary_id, PdfPhoto.content_hash == processed.content_hash).first())
    if not row:
        row = PdfPhoto(itinerary_id=itinerary_id, content_hash=processed.content_hash,
                       content=processed.content, thumb=processed.thumb)
        db.add(row)
        db.flush()
    return row


def load_chosen(db: Session, itinerary_id: int, plan: Dict[str, Any], folder: Path
                ) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """A saved plan as files for the PDF: ({slot: (path, caption, credit) or None}, {path: photo_id})."""
    ids = {e["photo_id"] for e in plan.values() if e}
    rows = db.query(PdfPhoto).filter(PdfPhoto.itinerary_id == itinerary_id, PdfPhoto.id.in_(ids)).all() if ids else []
    paths: Dict[int, Path] = {}
    for row in rows:
        paths[row.id] = folder / f"saved_{row.id}.jpg"
        paths[row.id].write_bytes(row.content)
    chosen: Dict[str, Any] = {}
    for slot, entry in plan.items():
        if not entry:
            chosen[slot] = None
        elif entry["photo_id"] in paths:
            chosen[slot] = (paths[entry["photo_id"]], entry.get("caption", ""), entry.get("credit", ""))
    return chosen, {str(path): photo_id for photo_id, path in paths.items()}


def save_plan(db: Session, itinerary_id: int, version_id: int, slots: Dict[str, Any], known: Dict[str, int]) -> None:
    """Record on the version what the PDF printed in each slot."""
    plan: Dict[str, Optional[Dict[str, Any]]] = {}
    ids = dict(known)
    for slot, value in slots.items():
        if not value:
            plan[slot] = None
            continue
        path, caption, credit = value
        if str(path) not in ids:
            try:
                ids[str(path)] = store_photo(db, itinerary_id, Path(path).read_bytes()).id
            except (OSError, lib.ImageError) as exc:  # the PDF is made; only the editor preview misses this one
                logger.warning("PDF picture %s not saved for the editor: %s", path, exc)
                continue
        plan[slot] = {"photo_id": ids[str(path)], "caption": caption, "credit": credit}
    version = db.get(ItineraryVersion, version_id)
    version.snapshot_json = {**(version.snapshot_json or {}), "photo_plan": plan}


# --- Pictures filed in the Image Database, when staff say yes -------------------------------------------------------

_FINGERPRINTS: Dict[Tuple[int, str], Tuple[int, Tuple[float, ...]]] = {}  # a stored picture never changes


def _fingerprint(data: bytes) -> Tuple[int, Tuple[float, ...]]:
    """What a picture looks like, so a re-saved or resized copy is recognised as the same one."""
    with Image.open(io.BytesIO(data)) as source:
        img = source.convert("RGB")
    pixels = img.convert("L").resize((17, 16), Image.LANCZOS).tobytes()
    bits = 0
    for y in range(16):
        for x in range(16):
            bits = (bits << 1) | (pixels[y * 17 + x] > pixels[y * 17 + x + 1])
    return bits, tuple(ImageStat.Stat(img).mean)


def _same_picture(a: Tuple[int, Tuple[float, ...]], b: Tuple[int, Tuple[float, ...]]) -> bool:
    return bin(a[0] ^ b[0]).count("1") <= 12 and max(abs(x - y) for x, y in zip(a[1], b[1])) <= 6


def _stored_fingerprints(db: Session) -> list:
    keys = [(i, h) for i, h in db.query(ImageAsset.id, ImageAsset.content_hash).all()]
    missing = [i for i, h in keys if (i, h) not in _FINGERPRINTS]
    for start in range(0, len(missing), 200):
        for image_id, content_hash, thumb in (db.query(ImageAsset.id, ImageAsset.content_hash, ImageAsset.thumb)
                                              .filter(ImageAsset.id.in_(missing[start:start + 200])).all()):
            _FINGERPRINTS[(image_id, content_hash)] = _fingerprint(thumb)
    return [(key[0], _FINGERPRINTS[key]) for key in keys]


def _sight_name(caption: str, credit: str) -> str:
    """The name of what the picture shows: the photo's own title when it came with one, else its caption."""
    title = re.sub(r"\s*\([^()]*\)\s*$", "", credit or "")  # "Title: artist (licence)"
    title = title.rsplit(": ", 1)[0]
    return (title or re.sub(r"^(Coming next|Journey memories):\s*", "", caption or "")).strip()


def _asset(processed: lib.ProcessedImage, region: str, country: str, name: str, origin: str) -> ImageAsset:
    return ImageAsset(region=region, country=country, place=name[:160], source_url=None, original_name=origin,
                      content_hash=processed.content_hash, content=processed.content, thumb=processed.thumb,
                      width=processed.width, height=processed.height, size_bytes=len(processed.content))


def keep_in_image_database(db: Session, content: bytes, name: str, destination: str) -> Dict[str, Any]:
    """File a picture staff added in the editor, with the place name they typed (optional)."""
    processed = lib.process_image(content)
    mark = _fingerprint(processed.thumb)
    name = (name or "").strip()[:160]
    for image_id, other in _stored_fingerprints(db):
        if _same_picture(mark, other):
            row = db.query(ImageAsset).options(defer(ImageAsset.content), defer(ImageAsset.thumb)).filter(ImageAsset.id == image_id).one()
            if name:
                row.place = name
            result = {"saved": True, "duplicate": True, "country": row.country}
            db.commit()
            return result
    found = lib.match_countries(name) or lib.match_countries(destination)
    if not found:
        return {"saved": False, "duplicate": False, "country": ""}
    region, country = found[0]
    db.add(_asset(processed, region, country, name, "added in the editor"))
    db.commit()
    return {"saved": True, "duplicate": False, "country": country}


def add_to_image_database(db: Session, brochure: Dict[str, Any], slots: Dict[str, Any], destination: str,
                          save: bool = True) -> int:
    """File each printed picture under its country with its sight name. Pictures already there are left alone.
    Returns how many are new; with save=False they are only counted."""
    trip = lib.match_countries(destination)
    days = {day["number"]: day for day in brochure["days"]}

    def order(item) -> Tuple[int, int]:
        match = re.match(r"day(\d+)\.(\w+)", item[0])
        # a day's banner names a picture best; the other places reuse pictures of other days
        return (0, int(match.group(1))) if match and match.group(2) == "banner" else (1, 0)

    known = _stored_fingerprints(db)
    seen, added = set(), 0
    for slot, value in sorted(slots.items(), key=order):
        if not value or str(value[0]) in seen:
            continue
        seen.add(str(value[0]))
        path, caption, credit = value
        try:
            processed = lib.process_image(Path(path).read_bytes())
        except (OSError, lib.ImageError) as exc:
            logger.warning("PDF picture %s not filed in the Image Database: %s", path, exc)
            continue
        mark = _fingerprint(processed.thumb)
        if any(_same_picture(mark, other) for _id, other in known):
            continue
        match = re.match(r"day(\d+)\.", slot)
        day = days.get(int(match.group(1))) if match else None
        city = (day or {}).get("overnight", "").split(",")[0].strip()
        name = _sight_name(caption, credit) or city
        found = (lib.match_countries(name) or (lib.match_countries(f"{day['overnight']} {day['title']}") if day else [])
                 or trip)
        if not found:
            continue
        region, country = found[0]
        if save:
            db.add(_asset(processed, region, country, name, "from a PDF"))
        known.append((None, mark))
        added += 1
    db.commit()
    return added
