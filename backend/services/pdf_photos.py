"""The pictures of an itinerary's PDF.

Each version remembers which picture was printed in every slot (snapshot_json["photo_plan"]), so the editor can
show them and staff can replace any of them. A plan entry is {"photo_id", "caption", "credit"} or None (no picture).
The picture bytes are kept in the database (pdf_photos), so they survive on any server instance.
"""
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session, defer

from backend.models import ItineraryVersion, PdfPhoto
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
