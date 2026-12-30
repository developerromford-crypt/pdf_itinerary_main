import shutil
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session, defer

from backend.config import PDF_STORAGE_DIR
from backend.database import get_db
from backend.models import GeneratedPDF, ImageAsset, Itinerary, ItineraryVersion, PdfPhoto
from backend.pdf.generator import REGIONAL_THEMES, build_brochure, generate_itinerary_pdf, resolve_picture_slots
from backend.schemas import PDFGenerateRequest, PhotoKeepRequest, PhotoSourceRequest
from backend.services import image_library as lib
from backend.services import pdf_photos
from backend.services.destinations import build_itinerary_filename, resolve_destination_mapping
from backend.services.itinerary_service import get_itinerary_by_id, serialize_itinerary

router = APIRouter(prefix="/api", tags=["PDF"])


@router.get("/pdf/templates")
def list_pdf_templates():
    return {
        "templates": [
            {"id": k, "label": v["label"], "tagline": v["tagline"]}
            for k, v in REGIONAL_THEMES.items()
        ]
    }


@router.post("/itineraries/{itinerary_id}/pdf")
def generate_pdf(itinerary_id: int, payload: PDFGenerateRequest, db: Session = Depends(get_db)):
    itinerary = get_itinerary_by_id(db, itinerary_id)
    if not itinerary:
        raise HTTPException(status_code=404, detail="Itinerary not found")

    serialized = serialize_itinerary(itinerary, version_number=payload.version_number)
    active = serialized.get("active_version")
    if not active:
        raise HTTPException(status_code=400, detail="No version available for this itinerary")

    manual_rows: list = []
    if payload.photo_mode == "manual":
        ids = list(dict.fromkeys(payload.image_ids))
        found = {r.id: r for r in db.query(ImageAsset).filter(ImageAsset.id.in_(ids)).all()} if ids else {}
        manual_rows = [(found[i].place, found[i].country, found[i].content) for i in ids if i in found]
        if not manual_rows:
            raise HTTPException(status_code=400, detail="Select at least one picture from the Image Database first.")

    mapping = resolve_destination_mapping(db, itinerary.destination_country, itinerary.destination_cities)
    template_used = payload.template_override or mapping["pdf_template"]
    filename = build_itinerary_filename(
        destination_country=itinerary.destination_country,
        num_days=itinerary.num_days,
        travel_date=itinerary.arrival_date,
        version_number=active["version_number"],
    )
    # Building a PDF with photos can take a minute; don't hold a database connection meanwhile
    # (Neon closes connections left idle inside an open transaction).
    itinerary_db_id, version_id = itinerary.id, active["id"]
    filename = _unused_filename(db, filename)
    photo_dir = Path(tempfile.mkdtemp(prefix="pdf_photos_"))
    try:
        chosen, known = None, {}
        if payload.photo_mode == "saved":
            chosen, known = pdf_photos.load_chosen(db, itinerary_db_id, active["photo_plan"], photo_dir)
        manual = None
        if payload.photo_mode == "manual":
            manual = []
            for n, (place, country, content) in enumerate(manual_rows):
                path = photo_dir / f"{n:03d}.jpg"
                path.write_bytes(content)
                manual.append({"path": path, "place": place, "country": country})
        db.commit()
        used: dict = {}
        local_path = generate_itinerary_pdf(itinerary_dict=serialized, filename=filename, template_name=template_used,
                                            manual_photos=manual, chosen_slots=chosen, used_slots=used)
        pdf_photos.save_plan(db, itinerary_db_id, version_id, used, known)
        _store_pdf_copy(db, filename, itinerary_db_id, Path(local_path).read_bytes())
    finally:
        shutil.rmtree(photo_dir, ignore_errors=True)

    return {
        "filename": filename,
        "itinerary_id": itinerary_db_id,
        "template_used": template_used,
        "region_name": mapping["region_name"],
        **_pdf_links(filename),
    }


def _pdf_links(filename: str) -> dict:
    return {"download_url": f"/api/pdf/download/{filename}", "preview_url": f"/api/pdf/preview/{filename}"}


def _unused_filename(db: Session, filename: str) -> str:
    """Earlier PDFs stay in the library, so a new one never takes the name of an old one."""
    stem, suffix = Path(filename).stem, Path(filename).suffix
    candidate, n = filename, 1
    while db.query(GeneratedPDF.id).filter(GeneratedPDF.filename == candidate).first():
        n += 1
        candidate = f"{stem}_{n}{suffix}"
    return candidate


def _store_pdf_copy(db: Session, filename: str, itinerary_id: int, content: bytes) -> None:
    db.add(GeneratedPDF(filename=filename, itinerary_id=itinerary_id, content=content, size_bytes=len(content)))
    db.commit()


def _pdf_meta(row: GeneratedPDF) -> dict:
    return {"filename": row.filename, "itinerary_id": row.itinerary_id,
            "created_at": row.created_at.isoformat() if row.created_at else None, **_pdf_links(row.filename)}


def _newest_pdfs(db: Session):
    return (db.query(GeneratedPDF).options(defer(GeneratedPDF.content))
            .order_by(GeneratedPDF.created_at.desc(), GeneratedPDF.id.desc()))


@router.get("/itineraries/{itinerary_id}/pdfs")
def list_itinerary_pdfs(itinerary_id: int, db: Session = Depends(get_db)):
    """Every PDF made for this itinerary, newest first."""
    return {"items": [_pdf_meta(r) for r in _newest_pdfs(db).filter(GeneratedPDF.itinerary_id == itinerary_id).all()]}


@router.get("/pdf/latest")
def latest_pdf(db: Session = Depends(get_db)):
    row = _newest_pdfs(db).filter(GeneratedPDF.itinerary_id.isnot(None)).first()
    return {"pdf": _pdf_meta(row) if row else None}


# --- Pictures shown in the itinerary editor ---------------------------------

def _itinerary_or_404(db: Session, itinerary_id: int) -> None:
    if not db.query(Itinerary.id).filter(Itinerary.id == itinerary_id).first():
        raise HTTPException(status_code=404, detail="Itinerary not found")


def _save_photo(db: Session, itinerary_id: int, raw: bytes) -> dict:
    try:
        row = pdf_photos.store_photo(db, itinerary_id, raw)
    except lib.ImageError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    return {"photo_id": row.id}


@router.post("/itineraries/{itinerary_id}/photos")
def add_photo(itinerary_id: int, payload: PhotoSourceRequest, db: Session = Depends(get_db)):
    _itinerary_or_404(db, itinerary_id)
    if payload.image_id is not None:
        raw = db.query(ImageAsset.content).filter(ImageAsset.id == payload.image_id).scalar()
        if raw is None:
            raise HTTPException(status_code=404, detail="Picture not found")
    else:
        db.rollback()  # nothing to keep open while the download runs
        try:
            raw, _source = lib.download_picture(payload.url or "")
        except lib.ImageError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return _save_photo(db, itinerary_id, raw)


@router.post("/itineraries/{itinerary_id}/photos/auto")
def fill_photos(itinerary_id: int, version_number: Optional[int] = None, db: Session = Depends(get_db)):
    """Choose pictures for the empty slots without making a PDF, so the editor can show the current ones."""
    itinerary = get_itinerary_by_id(db, itinerary_id)
    if not itinerary:
        raise HTTPException(status_code=404, detail="Itinerary not found")
    serialized = serialize_itinerary(itinerary, version_number=version_number)
    active = serialized.get("active_version")
    if not active:
        raise HTTPException(status_code=400, detail="No version available for this itinerary")
    mapping = resolve_destination_mapping(db, itinerary.destination_country, itinerary.destination_cities)
    saved, itinerary_db_id, version_id = active["photo_plan"], itinerary.id, active["id"]
    photo_dir = Path(tempfile.mkdtemp(prefix="pdf_photos_"))
    try:
        chosen, known = pdf_photos.load_chosen(db, itinerary_db_id, saved, photo_dir)
        db.commit()  # finding pictures can take a while
        _brochure, slots = resolve_picture_slots(serialized, mapping["pdf_template"], chosen_slots=chosen)
        # A slot nothing was found for stays open, so a later try can still fill it
        slots = {name: value for name, value in slots.items() if value or name in saved}
        version = db.get(ItineraryVersion, version_id)
        meanwhile = (version.snapshot_json or {}).get("photo_plan") or {}  # e.g. a PDF made while we were looking
        pdf_photos.save_plan(db, itinerary_db_id, version_id, slots, known)
        plan = {**version.snapshot_json["photo_plan"], **meanwhile}
        version.snapshot_json = {**version.snapshot_json, "photo_plan": plan}
        db.commit()
    finally:
        shutil.rmtree(photo_dir, ignore_errors=True)
    return {"photo_plan": plan}


@router.post("/itineraries/{itinerary_id}/photos/save-to-database")
def save_pdf_photos(itinerary_id: int, version_number: Optional[int] = None, dry_run: bool = False,
                    db: Session = Depends(get_db)):
    """File the PDF's pictures in the Image Database, once staff said yes. dry_run only counts the new ones."""
    itinerary = get_itinerary_by_id(db, itinerary_id)
    if not itinerary:
        raise HTTPException(status_code=404, detail="Itinerary not found")
    serialized = serialize_itinerary(itinerary, version_number=version_number)
    active = serialized.get("active_version")
    if not active:
        raise HTTPException(status_code=400, detail="No version available for this itinerary")
    template = resolve_destination_mapping(db, itinerary.destination_country, itinerary.destination_cities)["pdf_template"]
    photo_dir = Path(tempfile.mkdtemp(prefix="pdf_photos_"))
    try:
        slots, _known = pdf_photos.load_chosen(db, itinerary.id, active["photo_plan"], photo_dir)
        count = pdf_photos.add_to_image_database(db, build_brochure(serialized, template), slots,
                                                 serialized.get("destination_country") or "", save=not dry_run)
    finally:
        shutil.rmtree(photo_dir, ignore_errors=True)
    return {"count": count}


@router.post("/itineraries/{itinerary_id}/photos/upload")
def upload_photo(itinerary_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    _itinerary_or_404(db, itinerary_id)
    raw = file.file.read(25 * 1024 * 1024 + 1)
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="That picture is larger than 25 MB.")
    return _save_photo(db, itinerary_id, raw)


@router.post("/itineraries/{itinerary_id}/photos/{photo_id}/keep")
def keep_photo(itinerary_id: int, photo_id: int, payload: PhotoKeepRequest, db: Session = Depends(get_db)):
    """Save a picture staff added to this itinerary in the Image Database too, so it can be searched and reused."""
    destination = db.query(Itinerary.destination_country).filter(Itinerary.id == itinerary_id).scalar()
    content = db.query(PdfPhoto.content).filter(PdfPhoto.id == photo_id, PdfPhoto.itinerary_id == itinerary_id).scalar()
    if content is None:
        raise HTTPException(status_code=404, detail="Picture not found")
    return pdf_photos.keep_in_image_database(db, content, payload.name, destination or "")


@router.get("/pdf/photos/{photo_id}/thumb")
def photo_thumbnail(photo_id: int, db: Session = Depends(get_db)):
    data = db.query(PdfPhoto.thumb).filter(PdfPhoto.id == photo_id).scalar()
    if data is None:
        raise HTTPException(status_code=404, detail="Picture not found")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000"})


def _pdf_response(filename: str, db: Session, inline: bool) -> Response:
    safe_name = Path(filename).name
    disposition = f'{"inline" if inline else "attachment"}; filename="{safe_name}"'
    file_path = PDF_STORAGE_DIR / safe_name
    if file_path.exists():
        return FileResponse(path=file_path, media_type="application/pdf", headers={"Content-Disposition": disposition})
    # Not on this server instance (e.g. another Vercel instance built it): serve the copy from the database
    row = db.query(GeneratedPDF).filter(GeneratedPDF.filename == safe_name).first()
    if not row:
        raise HTTPException(status_code=404, detail="PDF file not found")
    return Response(content=row.content, media_type="application/pdf", headers={"Content-Disposition": disposition})


@router.get("/pdf/download/{filename}")
def download_pdf(filename: str, db: Session = Depends(get_db)):
    return _pdf_response(filename, db, inline=False)


@router.get("/pdf/preview/{filename}")
def preview_pdf(filename: str, db: Session = Depends(get_db)):
    return _pdf_response(filename, db, inline=True)
