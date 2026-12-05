"""
Romford Holidays branded itinerary PDF generator.

Two layouts, chosen by the destination's PDF template:
  * "europe"  -> Euro Drive style: photo cover with orange accents, tour highlights,
                 day pages with a route strip, photo banners and navy info bars,
                 inclusions on a photo page. Contact: Europe office number.
  * anything else (Thailand, Malaysia, ...) -> Thailand style: full-bleed photo cover,
                 overview with hero photo, accommodation options, journey list,
                 day pages with photos, package page. Contact: Southeast Asia office number.

Photos come from, in priority order:
  1. Your own photos in backend/pdf/assets/photos  (<country>_cover.jpg, _hero.jpg, _day<n>.jpg)
  2. Wikimedia Commons photos matched to the itinerary's cities and activities (licensed for
     commercial use; credits are printed on the package page). See backend/pdf/images.py.
If neither is available, the navy brand panels are used.

Internal staff notes (internal_notes, day internal_notes) are never rendered.
"""

import json
import logging
import os
import re
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    KeepTogether,
    Flowable,
    Frame,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from backend.config import PDF_STORAGE_DIR, settings
from backend.pdf import images as photo_lookup

logger = logging.getLogger(__name__)


# --- Brand -----------------------------------------------------------------

# Brand Guidelines (24 Nov 2026): Navy #1C2655, Red #C94D3C, White
NAVY = colors.HexColor("#1C2655")
NAVY_DEEP = colors.HexColor("#0E1636")
ORANGE = colors.HexColor("#C94D3C")  # brand red
ORANGE_TINT = colors.HexColor("#F7E1DD")
INK = colors.HexColor("#2B2F3A")
MUTED = colors.HexColor("#6B7280")
LINE = colors.HexColor("#D9DEE8")
SOFT = colors.HexColor("#F3F5F9")
WHITE = colors.white

# Office numbers differ by collection (taken from the two brochure samples).
CONTACTS = {
    "europe": {
        "website": "www.romfordholidays.com",
        "phone": "+91 90722 22451",
        "email": "info@romfordholidays.com",
        "office": "Calicut | Valanchery | Perinthalmanna | London",
    },
    "thailand": {
        "website": "www.romfordholidays.com",
        "phone": "+91 9037885204",
        "email": "info@romfordholidays.com",
        "office": None,
    },
}

# Kept for the /api/pdf/templates listing.
REGIONAL_THEMES: Dict[str, Dict[str, Any]] = {
    "europe": {"label": "Euro Drive & Heritage Collection", "tagline": "Curated European Journeys, Scenic Drives & Cultural Heritage"},
    "thailand_malaysia": {"label": "Southeast Asia Tropical Collection", "tagline": "Islands, Rainforests & Vibrant Asian Capitals"},
    "africa": {"label": "Africa Safari & Wilderness Collection", "tagline": "Bespoke Safaris, Coastlines & Wildlife Encounters"},
    "central_asia": {"label": "Silk Road & Central Asia Collection", "tagline": "Historic Silk Road Cities, Steppe & Mountain Passes"},
    "other": {"label": "Romford Holidays Signature Collection", "tagline": "Tailor-Made International Travel Experiences"},
}

ASSET_DIR = Path(__file__).resolve().parent / "assets"
PHOTO_DIR = ASSET_DIR / "photos"
LOGO_DARK = ASSET_DIR / "romford_logo.png"
LOGO_LIGHT = ASSET_DIR / "romford_logo_light.png"
LOGO_RATIO = 332 / 982  # height / width of the logo artwork


# --- Fonts -----------------------------------------------------------------

_FONT_SETS = [
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\ariali.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf"),
]
_NARROW_SETS = [
    (r"C:\Windows\Fonts\ARIALN.TTF", r"C:\Windows\Fonts\ARIALNB.TTF"),
    ("/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf"),
]


def _register_fonts() -> Tuple[str, str, str, str]:
    regular, bold, narrow, narrow_bold = "Helvetica", "Helvetica-Bold", None, None
    for reg, bld, ita in _FONT_SETS:
        if os.path.exists(reg) and os.path.exists(bld):
            pdfmetrics.registerFont(TTFont("RomfordSans", reg))
            pdfmetrics.registerFont(TTFont("RomfordSans-Bold", bld))
            pdfmetrics.registerFont(TTFont("RomfordSans-Italic", ita if os.path.exists(ita) else reg))
            pdfmetrics.registerFontFamily(
                "RomfordSans", normal="RomfordSans", bold="RomfordSans-Bold",
                italic="RomfordSans-Italic", boldItalic="RomfordSans-Bold",
            )
            regular, bold = "RomfordSans", "RomfordSans-Bold"
            break
    for reg, bld in _NARROW_SETS:
        if os.path.exists(reg) and os.path.exists(bld):
            pdfmetrics.registerFont(TTFont("RomfordNarrow", reg))
            pdfmetrics.registerFont(TTFont("RomfordNarrow-Bold", bld))
            narrow, narrow_bold = "RomfordNarrow", "RomfordNarrow-Bold"
            break
    return regular, bold, narrow or bold, narrow_bold or bold


FONT, FONT_BOLD, FONT_NARROW, FONT_NARROW_BOLD = _register_fonts()


# --- Generic helpers -------------------------------------------------------

def _e(value: Any) -> str:
    return escape(str(value if value is not None else ""))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")


def _find_local_photo(keys: List[str]) -> Optional[Path]:
    for key in keys:
        for ext in (".jpg", ".jpeg", ".png"):
            candidate = PHOTO_DIR / f"{key}{ext}"
            if candidate.exists():
                return candidate
    return None


def _draw_cover_image(c, path: Path, x: float, y: float, w: float, h: float) -> None:
    """Scale an image to fill the box and crop the overflow (object-fit: cover)."""
    reader = ImageReader(str(path))
    iw, ih = reader.getSize()
    scale = max(w / iw, h / ih)
    dw, dh = iw * scale, ih * scale
    c.saveState()
    clip = c.beginPath()
    clip.rect(x, y, w, h)
    c.clipPath(clip, stroke=0, fill=0)
    c.drawImage(reader, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh, mask="auto")
    c.restoreState()


def _fit_size(text: str, font: str, size: float, max_width: float, min_size: float = 8) -> float:
    while pdfmetrics.stringWidth(text, font, size) > max_width and size > min_size:
        size -= 1
    return size


def _spaced_text_width(text: str, font: str, size: float, spacing: float) -> float:
    return pdfmetrics.stringWidth(text, font, size) + spacing * max(len(text) - 1, 0)


def _draw_spaced_centered(c, text: str, y: float, font: str, size: float, spacing: float, color, page_width: float) -> None:
    width = _spaced_text_width(text, font, size, spacing)
    t = c.beginText()
    t.setFont(font, size)
    t.setCharSpace(spacing)
    t.setFillColor(color)
    t.setTextOrigin((page_width - width) / 2, y)
    t.textOut(text)
    c.drawText(t)


def _wrap_words(text: str, font: str, size: float, max_width: float) -> List[str]:
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _draw_footer(c, page_no: int, page_width: float, contact: Dict[str, Any], deep: bool = False) -> None:
    bar_h = (17 if contact.get("office") else 13) * mm
    c.saveState()
    c.setFillColor(NAVY_DEEP if deep else NAVY)
    c.rect(0, 0, page_width, bar_h, stroke=0, fill=1)
    c.setFillColor(WHITE)
    base = 5.2 * mm
    c.setFont(FONT, 7.5)
    c.drawString(18 * mm, base + (4 * mm if contact.get("office") else 0), contact["website"])
    c.drawString(78 * mm, base + (4 * mm if contact.get("office") else 0), contact["phone"])
    c.drawString(128 * mm, base + (4 * mm if contact.get("office") else 0), contact["email"])
    c.setFont(FONT_BOLD, 8.5)
    c.drawRightString(page_width - 18 * mm, base + (4 * mm if contact.get("office") else 0), f"{page_no:02d}")
    if contact.get("office"):
        c.setFont(FONT, 6.5)
        c.drawString(18 * mm, base - 0.5 * mm, contact["office"])
    c.restoreState()


# --- Flowables -------------------------------------------------------------

class CroppedImage(Flowable):
    """Photo that fills a box and is cropped to it, optionally with rounded corners."""

    def __init__(self, path: Path, width: float, height: float, radius: float = 0, caption: Optional[str] = None):
        super().__init__()
        self.path, self.width, self.height, self.radius = path, width, height, radius

    def draw(self):
        c = self.canv
        if self.radius:
            c.saveState()
            clip = c.beginPath()
            clip.roundRect(0, 0, self.width, self.height, self.radius)
            c.clipPath(clip, stroke=0, fill=0)
            _draw_cover_image(c, self.path, 0, 0, self.width, self.height)
            c.restoreState()
        else:
            _draw_cover_image(c, self.path, 0, 0, self.width, self.height)


class PhotoBanner(Flowable):
    """Photo banner with an optional orange tag (top-left) and navy title bar (bottom)."""

    def __init__(self, path: Optional[Path], width: float, height: float, tag: Optional[str] = None,
                 title: Optional[str] = None, radius: float = 0):
        super().__init__()
        self.path, self.width, self.height = path, width, height
        self.tag, self.title, self.radius = tag, title, radius

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        c.saveState()
        clip = c.beginPath()
        if self.radius:
            clip.roundRect(0, 0, w, h, self.radius)
        else:
            clip.rect(0, 0, w, h)
        c.clipPath(clip, stroke=0, fill=0)
        if self.path:
            _draw_cover_image(c, self.path, 0, 0, w, h)
        else:
            c.setFillColor(NAVY)
            c.rect(0, 0, w, h, stroke=0, fill=1)
        if self.title:
            bar_h = h * 0.26
            c.setFillColor(NAVY)
            c.setFillAlpha(0.9)
            c.rect(0, 0, w, bar_h, stroke=0, fill=1)
            c.setFillAlpha(1)
            size = _fit_size(self.title, FONT_NARROW_BOLD, 24, w - 12 * mm, min_size=12)
            c.setFillColor(WHITE)
            c.setFont(FONT_NARROW_BOLD, size)
            c.drawString(6 * mm, bar_h / 2 - size * 0.32, self.title)
        c.restoreState()
        if self.tag:
            c.saveState()
            c.setFont(FONT_BOLD, 8.5)
            tag_w = pdfmetrics.stringWidth(self.tag, FONT_BOLD, 8.5) + 8 * mm
            c.setFillColor(ORANGE)
            c.rect(0, h - 9 * mm, tag_w, 9 * mm, stroke=0, fill=1)
            c.setFillColor(WHITE)
            c.drawString(4 * mm, h - 6.2 * mm, self.tag)
            c.restoreState()


class RouteStrip(Flowable):
    """Horizontal route line with a dot per stop; the current day's stop is highlighted."""

    def __init__(self, stops: List[str], current: int, width: float, height: float = 13 * mm):
        super().__init__()
        self.stops, self.current, self.width, self.height = stops, current, width, height

    def draw(self):
        c = self.canv
        n = len(self.stops)
        pad = 10 * mm
        y = 4 * mm
        c.setStrokeColor(LINE)
        c.setLineWidth(1.2)
        c.line(pad, y, self.width - pad, y)
        for i, stop in enumerate(self.stops):
            x = pad + (self.width - 2 * pad) * (i / (n - 1) if n > 1 else 0.5)
            active = i == self.current
            c.setFillColor(ORANGE if active else colors.HexColor("#B8C0CF"))
            c.circle(x, y, (2.2 if active else 1.5) * mm, stroke=0, fill=1)
            c.setFillColor(NAVY if active else MUTED)
            c.setFont(FONT_BOLD if active else FONT, 6.3)
            c.drawCentredString(x, y + 4 * mm, stop.upper()[:20])


BODY_FRAME_HEIGHT = A4[1] - 50 * mm  # matches the interior body frame in generate_itinerary_pdf


class FitOrSkip(Flowable):
    """Draw the wrapped flowable only if it fits in the space left on the page; never start a page with it."""

    def __init__(self, inner: Flowable):
        super().__init__()
        self.inner = inner
        self._skip = False

    def wrap(self, avail_width, avail_height):
        w, h = self.inner.wrap(avail_width, avail_height)
        at_top_of_page = avail_height >= BODY_FRAME_HEIGHT - 1
        self._skip = h > avail_height or at_top_of_page
        self.width, self.height = (0, 0) if self._skip else (w, h)
        return self.width, self.height

    def split(self, avail_width, avail_height):
        return [] if self._skip else [self]

    def draw(self):
        if not self._skip:
            self.inner.drawOn(self.canv, 0, 0)


class NumberBadge(Flowable):
    def __init__(self, number: str, size: float = 12 * mm):
        super().__init__()
        self.number, self.width, self.height = number, size, size

    def draw(self):
        c = self.canv
        c.setFillColor(ORANGE_TINT)
        c.circle(self.width / 2, self.height / 2, self.width / 2, stroke=0, fill=1)
        c.setFillColor(ORANGE)
        c.setFont(FONT_NARROW_BOLD, 15)
        c.drawCentredString(self.width / 2, self.height / 2 - 5, self.number)


# Package inclusion icons (Brand Guidelines: "matching icons and short labels for confirmed package inclusions").
# Only the itinerary's inclusions are scanned, never the exclusions.
INCLUSION_ICONS = [
    # (label, glyph, words that signal it in an inclusion line)
    ("Flights", "plane", ["flight", "flights", "airfare", "air ticket"]),
    ("Hotel Stay", "bed", ["hotel", "hotels", "night", "nights", "accommodation", "resort", "room", "stay"]),
    ("Breakfast", "cup", ["breakfast", "breakfasts"]),
    ("Meals", "cup", ["lunch", "lunches", "dinner", "dinners", "meals", "half board", "full board"]),
    ("Private Transfers", "car", ["transfer", "transfers", "pick-up", "pickup", "drop-off"]),
    ("Car Rental", "car", ["car rental", "rental car", "car hire", "self-drive", "self drive"]),
    ("Sightseeing", "camera", ["sightseeing", "city tour", "guided tour", "temple", "museum", "visit", "visits"]),
    ("Activities", "star", ["activity", "activities", "show", "safari", "speedboat", "boat", "cruise", "excursion", "park", "tour"]),
    ("Insurance", "shield", ["insurance"]),
    ("Visa", "doc", ["visa"]),
]


def inclusion_icon_items(inclusions: List[str]) -> List[Tuple[str, str]]:
    text = " ".join(inclusions or [])
    items: List[Tuple[str, str]] = []
    for label, glyph, words in INCLUSION_ICONS:
        if photo_lookup.mentions(words, text):
            if label == "Meals" and any(lbl == "Breakfast" for lbl, _ in items) and not photo_lookup.mentions(
                ["lunch", "lunches", "dinner", "dinners", "meals", "half board", "full board"], text):
                continue
            items.append((label, glyph))
    return items[:6]


def _draw_glyph(c, glyph: str, cx: float, cy: float, s: float) -> None:
    """Simple white line/solid glyphs centred on (cx, cy); s is the half-size."""
    c.saveState()
    c.setFillColor(WHITE)
    c.setStrokeColor(WHITE)
    c.setLineWidth(s * 0.16)
    c.setLineCap(1)
    c.setLineJoin(1)
    if glyph == "bed":
        c.rect(cx - s, cy - s * 0.35, s * 2, s * 0.55, stroke=0, fill=1)            # mattress
        c.rect(cx - s, cy - s * 0.75, s * 0.18, s * 1.5, stroke=0, fill=1)           # headboard
        c.rect(cx + s * 0.82, cy - s * 0.75, s * 0.18, s * 0.7, stroke=0, fill=1)    # foot
        c.roundRect(cx - s * 0.72, cy + s * 0.25, s * 0.6, s * 0.35, s * 0.12, stroke=0, fill=1)  # pillow
    elif glyph == "cup":
        c.roundRect(cx - s * 0.75, cy - s * 0.7, s * 1.2, s * 1.05, s * 0.2, stroke=0, fill=1)
        c.circle(cx + s * 0.62, cy - s * 0.15, s * 0.3, stroke=1, fill=0)
        for dx in (-0.4, 0.0):
            c.line(cx + s * dx, cy + s * 0.55, cx + s * dx, cy + s * 0.9)
    elif glyph == "car":
        c.roundRect(cx - s, cy - s * 0.35, s * 2, s * 0.65, s * 0.2, stroke=0, fill=1)
        p = c.beginPath()
        p.moveTo(cx - s * 0.6, cy + s * 0.3)
        p.lineTo(cx - s * 0.35, cy + s * 0.75)
        p.lineTo(cx + s * 0.4, cy + s * 0.75)
        p.lineTo(cx + s * 0.65, cy + s * 0.3)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        c.setFillColor(NAVY)
        c.circle(cx - s * 0.55, cy - s * 0.4, s * 0.28, stroke=0, fill=1)
        c.circle(cx + s * 0.55, cy - s * 0.4, s * 0.28, stroke=0, fill=1)
        c.setFillColor(WHITE)
        c.circle(cx - s * 0.55, cy - s * 0.4, s * 0.16, stroke=0, fill=1)
        c.circle(cx + s * 0.55, cy - s * 0.4, s * 0.16, stroke=0, fill=1)
    elif glyph == "camera":
        c.roundRect(cx - s, cy - s * 0.6, s * 2, s * 1.2, s * 0.2, stroke=0, fill=1)
        c.rect(cx - s * 0.35, cy + s * 0.55, s * 0.7, s * 0.25, stroke=0, fill=1)
        c.setFillColor(NAVY)
        c.circle(cx, cy, s * 0.42, stroke=0, fill=1)
        c.setFillColor(WHITE)
        c.circle(cx, cy, s * 0.24, stroke=0, fill=1)
    elif glyph == "plane":
        p = c.beginPath()
        p.moveTo(cx - s, cy)
        p.lineTo(cx + s * 0.8, cy + s * 0.12)
        p.lineTo(cx + s, cy)
        p.lineTo(cx + s * 0.8, cy - s * 0.12)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        for sign in (1, -1):
            w = c.beginPath()
            w.moveTo(cx - s * 0.1, cy)
            w.lineTo(cx - s * 0.45, cy + sign * s * 0.95)
            w.lineTo(cx - s * 0.2, cy + sign * s * 0.95)
            w.lineTo(cx + s * 0.35, cy)
            w.close()
            c.drawPath(w, stroke=0, fill=1)
        c.line(cx - s * 0.85, cy, cx - s * 1.0, cy + s * 0.4)
        c.line(cx - s * 0.85, cy, cx - s * 1.0, cy - s * 0.4)
    elif glyph == "star":
        import math
        p = c.beginPath()
        for i in range(10):
            r = s if i % 2 == 0 else s * 0.42
            a = math.pi / 2 + i * math.pi / 5
            x, y = cx + r * math.cos(a), cy + r * math.sin(a)
            p.moveTo(x, y) if i == 0 else p.lineTo(x, y)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
    elif glyph == "shield":
        p = c.beginPath()
        p.moveTo(cx, cy + s)
        p.lineTo(cx + s * 0.8, cy + s * 0.65)
        p.curveTo(cx + s * 0.8, cy - s * 0.2, cx + s * 0.4, cy - s * 0.75, cx, cy - s)
        p.curveTo(cx - s * 0.4, cy - s * 0.75, cx - s * 0.8, cy - s * 0.2, cx - s * 0.8, cy + s * 0.65)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
    else:  # doc
        c.rect(cx - s * 0.65, cy - s * 0.85, s * 1.3, s * 1.7, stroke=0, fill=1)
        c.setStrokeColor(NAVY)
        for dy in (0.35, 0.0, -0.35):
            c.line(cx - s * 0.4, cy + s * dy, cx + s * 0.4, cy + s * dy)
    c.restoreState()


class InclusionIconStrip(Flowable):
    """Row of navy icon badges with short labels, one per confirmed inclusion type."""

    def __init__(self, items: List[Tuple[str, str]], width: float, height: float = 22 * mm):
        super().__init__()
        self.items, self.width, self.height = items, width, height

    def draw(self):
        c = self.canv
        n = len(self.items)
        slot = self.width / max(n, 1)
        radius = 6.2 * mm
        cy = self.height - radius - 1 * mm
        for i, (label, glyph) in enumerate(self.items):
            cx = slot * i + slot / 2
            c.setFillColor(NAVY)
            c.circle(cx, cy, radius, stroke=0, fill=1)
            c.setFillColor(ORANGE)
            c.rect(cx + radius * 0.45, cy + radius * 0.45, radius * 0.38, radius * 0.38, stroke=0, fill=1)
            _draw_glyph(c, glyph, cx, cy, radius * 0.5)
            c.setFillColor(NAVY)
            c.setFont(FONT_BOLD, 7.6)
            c.drawCentredString(cx, 1.2 * mm, label)


def _inclusion_icons(ctx: Dict[str, Any], content_w: float) -> List[Flowable]:
    items = inclusion_icon_items(ctx["inclusions"])
    if not items:
        return []
    strip = Table([[InclusionIconStrip(items, content_w - 8 * mm)]], colWidths=[content_w])
    strip.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4 * mm), ("RIGHTPADDING", (0, 0), (-1, -1), 4 * mm),
    ]))
    return [strip, Spacer(1, 8)]


# --- Page templates --------------------------------------------------------

def _draw_thailand_cover(c, doc, data: Dict[str, Any]) -> None:
    W, H = A4
    c.saveState()
    photo = data["cover_photo"]
    if photo:
        _draw_cover_image(c, photo, 0, 0, W, H)
        c.setFillColor(NAVY)
        c.setFillAlpha(0.45)
        c.rect(0, 0, W, H, stroke=0, fill=1)
        c.setFillAlpha(0.55)
        c.rect(0, 0, W, H * 0.35, stroke=0, fill=1)
        c.setFillAlpha(1)
    else:
        c.setFillColor(NAVY)
        c.rect(0, 0, W, H, stroke=0, fill=1)
        c.setStrokeColor(WHITE)
        c.setStrokeAlpha(0.07)
        c.setLineWidth(1)
        for radius_mm in (90, 130, 170, 210):
            c.circle(W * 0.78, H * 0.22, radius_mm * mm, stroke=1, fill=0)
        c.setStrokeAlpha(1)

    logo_w = 64 * mm
    c.drawImage(str(LOGO_LIGHT), (W - logo_w) / 2, H - 62 * mm, width=logo_w, height=logo_w * LOGO_RATIO, mask="auto")

    country = data["country"]
    size = _fit_size(country, FONT_BOLD, 46, W - 40 * mm, min_size=20)
    title_y = H * 0.50
    _draw_spaced_centered(c, country, title_y, FONT_BOLD, size, 9, WHITE, W)
    _draw_spaced_centered(c, data["cities_line"], title_y - 14 * mm, FONT, 13, 2.2, WHITE, W)

    label = data["duration_label"]
    pill_size, pill_spacing = 10, 1.4
    pill_w = _spaced_text_width(label, FONT_BOLD, pill_size, pill_spacing) + 14 * mm
    pill_h = 9 * mm
    pill_y = title_y - 30 * mm
    c.setFillColor(ORANGE)
    c.roundRect((W - pill_w) / 2, pill_y, pill_w, pill_h, pill_h / 2, stroke=0, fill=1)
    _draw_spaced_centered(c, label, pill_y + 3.1 * mm, FONT_BOLD, pill_size, pill_spacing, WHITE, W)

    c.setFillColor(WHITE)
    c.setFont(FONT, 10)
    c.drawCentredString(W / 2, 30 * mm, data["travellers_line"])
    _draw_footer(c, 1, W, data["contact"], deep=True)
    c.restoreState()


def _draw_europe_cover(c, doc, data: Dict[str, Any]) -> None:
    W, H = A4
    c.saveState()
    photo = data["cover_photo"]
    if photo:
        _draw_cover_image(c, photo, 0, 0, W, H)
        c.setFillColor(NAVY_DEEP)
        c.setFillAlpha(0.5)
        c.rect(0, 0, W, H, stroke=0, fill=1)
        c.setFillAlpha(0.35)
        c.rect(0, 0, W, H * 0.4, stroke=0, fill=1)
        c.setFillAlpha(1)
    else:
        c.setFillColor(NAVY)
        c.rect(0, 0, W, H, stroke=0, fill=1)

    # Orange accent bars top and bottom
    c.setFillColor(ORANGE)
    c.rect(0, H - 3 * mm, W, 3 * mm, stroke=0, fill=1)
    c.rect(0, 0, W, 3 * mm, stroke=0, fill=1)

    logo_w = 58 * mm
    c.drawImage(str(LOGO_LIGHT), (W - logo_w) / 2, H - 50 * mm, width=logo_w, height=logo_w * LOGO_RATIO, mask="auto")

    left = 18 * mm
    c.setFillColor(WHITE)
    c.setFont(FONT_NARROW_BOLD, 9)
    c.drawString(left, H * 0.66, "EUROPEAN SELF-DRIVE COLLECTION")

    # Big title: brand line in white, itinerary title in orange
    y = H * 0.56
    c.setFillColor(WHITE)
    c.setFont(FONT_NARROW_BOLD, 50)
    c.drawString(left, y, "EURO DRIVE")
    y -= 17 * mm
    c.setFillColor(ORANGE)
    size = 40
    for line in _wrap_words(data["title_upper"], FONT_NARROW_BOLD, size, W - 2 * left)[:3]:
        c.setFont(FONT_NARROW_BOLD, _fit_size(line, FONT_NARROW_BOLD, size, W - 2 * left, min_size=20))
        c.drawString(left, y, line)
        y -= 14 * mm

    c.setFillColor(WHITE)
    c.setFont(FONT_NARROW_BOLD, 13)
    c.drawString(left, y - 4 * mm, data["duration_label"])
    c.setFont(FONT, 10)
    c.drawString(left, y - 10 * mm, data["cities_line"])

    # Three stat blocks
    stat_y = H * 0.30
    stat_x = [left, left + 64 * mm, left + 124 * mm]
    for x, (value, label) in zip(stat_x, data["stats"]):
        c.setFont(FONT_NARROW_BOLD, 26)
        c.drawString(x, stat_y, value)
        c.setFont(FONT_NARROW_BOLD, 7)
        c.drawString(x, stat_y - 6 * mm, label)

    # Route line of the trip
    c.setFont(FONT, 6.8)
    c.drawString(left, 12 * mm, data["route_line"])
    c.restoreState()


def _draw_interior(c, doc, data: Dict[str, Any]) -> None:
    W, H = A4
    c.saveState()
    logo_w = 34 * mm
    c.drawImage(str(LOGO_DARK), 18 * mm, H - 17 * mm, width=logo_w, height=logo_w * LOGO_RATIO, mask="auto")
    c.setFillColor(NAVY)
    if data["style"] == "europe":
        c.setFont(FONT_NARROW_BOLD, 8)
    else:
        c.setFont(FONT_BOLD, 7.5)
    c.drawRightString(W - 18 * mm, H - 12.5 * mm, data["header_text"])
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    c.line(18 * mm, H - 22 * mm, W - 18 * mm, H - 22 * mm)
    c.restoreState()
    _draw_footer(c, doc.page, W, data["contact"])


# --- Photos ----------------------------------------------------------------

LIBRARY_FILE = PHOTO_DIR / "library.json"

# Words that say nothing about what a photo shows; they are not required in a photo's title.
_GENERIC_WORDS = {
    "tour", "visit", "the", "and", "with", "from", "day", "trip", "free", "time", "leisure", "explore",
    "exploring", "arrival", "arrive", "departure", "depart", "transfer", "hotel", "check", "city", "town",
    "old", "street", "show", "walk", "walking", "evening", "morning", "afternoon", "optional", "private",
    "shared", "guided", "full", "half", "drive", "scenic", "surroundings", "orientation", "sightseeing",
    "highlights", "local", "lunch", "dinner", "breakfast", "return", "back", "boat", "ride", "stop",
}


def _load_library() -> List[Dict[str, Any]]:
    """Local photo library: backend/pdf/assets/photos/library.json (file, role, keywords, caption, credit)."""
    if not LIBRARY_FILE.exists():
        return []
    try:
        entries = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable photo library %s: %s", LIBRARY_FILE, exc)
        return []
    library = []
    for entry in entries if isinstance(entries, list) else []:
        path = PHOTO_DIR / str(entry.get("file") or "")
        if entry.get("file") and path.exists():
            library.append({**entry, "path": path, "keywords": [str(k) for k in entry.get("keywords") or []]})
    return library


def _subject_terms(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9]+", photo_lookup.normalize(text))
    return [w for w in words if len(w) >= 4 and w not in _GENERIC_WORDS]


def _day_text(day: Dict[str, Any]) -> str:
    parts = [day.get("title") or "", day.get("destination_city") or ""]
    parts += [a.get("title") or "" for a in day.get("activities") or []]
    parts += [a.get("location") or "" for a in day.get("activities") or []]
    return " ".join(parts)


def _collect_photos(
    country: str,
    cities: List[str],
    days: List[Dict[str, Any]],
    online: bool,
    title: str = "",
    hints: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Pick a photo for every slot (cover, hero, each day, a second photo per day), in this order:
      1. legacy files named <country>_cover / _hero / _day<n> that are NOT listed in library.json
      2. library.json photos whose keywords appear in that slot's itinerary text
      3. Wikimedia Commons photos whose title mentions the slot's subject:
         the AI's suggested landmark (photo_query) first, then the first activity, then the city
    A photo is used at most once per PDF. Credits for every photo used are returned for printing.
    """
    slug = _slug(country)
    library = _load_library()
    listed = {entry["file"] for entry in library}
    used: set = set()
    credits: List[str] = []
    captions: Dict[str, str] = {}

    hints = hints or {}
    cover_hint = str(hints.get("cover") or "")
    day_hints = {int(k): str(v) for k, v in (hints.get("days") or {}).items() if v}

    def hint_request(hint: str, places: List[str]) -> Optional[Tuple[str, List[str], List[str]]]:
        place_words = set(_subject_terms(" ".join(places)))
        subject = [w for w in _subject_terms(hint) if w not in place_words]
        return (hint, subject, places) if hint.strip() else None

    trip_text = " ".join([title, country, cover_hint, " ".join(cities)] + [_day_text(d) for d in days])

    def take(path: Path, caption: str = "", credit: str = "") -> Path:
        used.add(str(path))
        if caption:
            captions[str(path)] = caption
        if credit and credit not in credits:
            credits.append(credit)
        return path

    def legacy(name: str) -> Optional[Path]:
        path = _find_local_photo([name])
        if path and path.name not in listed and str(path) not in used:
            return take(path)
        return None

    def from_library(roles: List[str], text: str) -> Optional[Path]:
        for role in roles:
            for entry in library:
                if entry.get("role") == role and str(entry["path"]) not in used and photo_lookup.mentions(entry["keywords"], text):
                    return take(entry["path"], entry.get("caption", ""), entry.get("credit", ""))
        return None

    numbers = [int(d.get("day_number") or i + 1) for i, d in enumerate(days)]

    # Pass 1: local photos
    cover = legacy(f"{slug}_cover") or from_library(["cover", "hero"], trip_text)
    hero = legacy(f"{slug}_hero") or from_library(["hero", "cover"], trip_text)
    day_main: Dict[int, Optional[Path]] = {}
    day_second: Dict[int, Optional[Path]] = {}
    for number, day in zip(numbers, days):
        text = f"{_day_text(day)} {day_hints.get(number, '')}"
        day_main[number] = legacy(f"{slug}_day{number}") or from_library(["day", "hero", "cover"], text)
    for number, day in zip(numbers, days):
        day_second[number] = from_library(["day"], _day_text(day))

    # Pass 2: online lookups for the slots still empty
    if online:
        base_city = cities[0] if cities else country
        last_city = cities[-1] if cities else country
        requests: List[Tuple[str, List[str], List[str]]] = []
        slot_requests: Dict[str, List[Tuple[str, List[str], List[str]]]] = {}

        def plan(slot: str, *pairs: Tuple[str, List[str], List[str]]) -> None:
            slot_requests[slot] = list(pairs)
            for pair in pairs:
                if pair not in requests:
                    requests.append(pair)

        if not cover:
            hinted = hint_request(cover_hint, cities + [country]) if cover_hint else None
            plan("cover", *([hinted] if hinted else []), (f"{base_city} {country}", [], [base_city]))
        if not hero:
            plan("hero", (f"{last_city} {country}", [], [last_city]), (f"{base_city} {country}", [], [base_city]))
        for idx, (number, day) in enumerate(zip(numbers, days)):
            city = day.get("destination_city") or (cities[idx % len(cities)] if cities else country)
            acts = [a for a in day.get("activities") or [] if a.get("title")]
            city_pair = (f"{city} {country}", [], [city])
            hinted = hint_request(day_hints[number], [city]) if day_hints.get(number) else None
            if not day_main[number] and hinted:
                plan(f"day{number}", hinted, *([(f"{acts[0]['title']} {city}", _subject_terms(acts[0]["title"]), [city])] if acts and _subject_terms(acts[0]["title"]) else []), city_pair)
            elif not day_main[number]:
                if acts and _subject_terms(acts[0]["title"]):
                    plan(f"day{number}", (f"{acts[0]['title']} {city}", _subject_terms(acts[0]["title"]), [city]), city_pair)
                else:
                    plan(f"day{number}", city_pair)
            if not day_second[number] and len(acts) > 1 and _subject_terms(acts[1]["title"]):
                plan(f"day{number}b", (f"{acts[1]['title']} {city}", _subject_terms(acts[1]["title"]), [city]))

        # A city seen on several days needs several different photos of it.
        city_days: Dict[str, int] = {}
        for idx, day in enumerate(days):
            city = day.get("destination_city") or (cities[idx % len(cities)] if cities else country)
            city_days[f"{city} {country}"] = city_days.get(f"{city} {country}", 0) + 1
        want = {query: min(4, n + 1) for query, n in city_days.items()}
        found = photo_lookup.find_photos(requests, want=want) if requests else {}

        def from_online(slot: str) -> Optional[Path]:
            for query, _subject, _place in slot_requests.get(slot, []):
                for photo in found.get(query, []):
                    if photo.path not in used:
                        return take(Path(photo.path), photo.title, photo.credit)
            return None

        def any_unused(prefer: str) -> Optional[Path]:
            """Any photo found for this trip that is not used yet, photos of `prefer` first."""
            queries = sorted(found, key=lambda q: 0 if prefer and photo_lookup.mentions([prefer], q) else 1)
            for query in queries:
                for photo in found[query]:
                    if photo.path not in used:
                        return take(Path(photo.path), photo.title, photo.credit)
            return None

        cover = cover or from_online("cover")
        hero = hero or from_online("hero")
        for number in numbers:
            day_main[number] = day_main[number] or from_online(f"day{number}")
            day_second[number] = day_second[number] or from_online(f"day{number}b")
        # Days whose own searches found nothing get another photo of the trip instead of an empty panel.
        for idx, number in enumerate(numbers):
            if not day_main[number]:
                city = days[idx].get("destination_city") or ""
                day_main[number] = any_unused(city)
        # Spare photos of the same city become each day's second picture.
        for idx, number in enumerate(numbers):
            city = days[idx].get("destination_city") or ""
            if not day_second[number] and city:
                spare = next((p for q in found if photo_lookup.mentions([city], q)
                              for p in found[q] if p.path not in used), None)
                if spare:
                    day_second[number] = take(Path(spare.path), spare.title, spare.credit)

    # Last resort: never leave the cover, overview or a day without a picture when the trip has any photo.
    every = [p for p in [cover, hero] + list(day_main.values()) + list(day_second.values()) if p]
    if every:
        cover = cover or hero or every[0]
        hero = hero or next((p for p in every if p != cover), cover)
        for idx, number in enumerate(numbers):
            if not day_main[number]:
                day_main[number] = every[(idx + 1) % len(every)]

    days_out: Dict[int, List[Tuple[Path, str]]] = {}
    for number in numbers:
        photos = [p for p in (day_main[number], day_second[number]) if p]
        days_out[number] = [(p, captions.get(str(p), "")) for p in photos]

    return {"cover": cover, "hero": hero, "days": days_out, "credits": credits}


# --- Story builders --------------------------------------------------------

def _styles(style: str) -> Dict[str, ParagraphStyle]:
    eu = style == "europe"
    head_font = FONT_NARROW_BOLD if eu else FONT_BOLD
    return {
        "kicker": ParagraphStyle("Kicker", fontName=FONT_BOLD if not eu else FONT_NARROW_BOLD, fontSize=9 if eu else 8.5,
                                 leading=12, textColor=ORANGE, spaceAfter=4),
        "h_title": ParagraphStyle("HTitle", fontName=head_font, fontSize=26 if eu else 24, leading=30,
                                  textColor=ORANGE if eu else NAVY, spaceAfter=4),
        "h_day": ParagraphStyle("HDay", fontName=head_font, fontSize=24 if eu else 21, leading=27,
                                textColor=NAVY, spaceAfter=6),
        "sub": ParagraphStyle("Sub", fontName=FONT, fontSize=10.5, leading=14, textColor=MUTED, spaceAfter=10),
        "h2": ParagraphStyle("H2", fontName=FONT_NARROW_BOLD if eu else FONT_BOLD, fontSize=15 if eu else 13,
                             leading=18, textColor=NAVY, spaceBefore=14, spaceAfter=6),
        "section": ParagraphStyle("Section", fontName=FONT_NARROW_BOLD if eu else FONT_BOLD, fontSize=12 if eu else 9,
                                  leading=15, textColor=ORANGE, spaceBefore=12, spaceAfter=6,
                                  alignment=TA_CENTER if eu else 0),
        "body": ParagraphStyle("Body", fontName=FONT, fontSize=9.3, leading=13.5, textColor=INK, spaceAfter=4),
        "small": ParagraphStyle("Small", fontName=FONT, fontSize=8, leading=11, textColor=MUTED, spaceBefore=4),
        "cell": ParagraphStyle("Cell", fontName=FONT, fontSize=8.8, leading=11.5, textColor=INK),
        "cell_bold": ParagraphStyle("CellBold", fontName=FONT_BOLD, fontSize=8.8, leading=11.5, textColor=NAVY),
        "cell_head": ParagraphStyle("CellHead", fontName=FONT_BOLD, fontSize=7.8, leading=10, textColor=WHITE),
        "label": ParagraphStyle("Label", fontName=FONT_BOLD, fontSize=7, leading=9, textColor=MUTED),
        "label_white": ParagraphStyle("LabelWhite", fontName=FONT_NARROW_BOLD, fontSize=8, leading=10, textColor=WHITE),
        "value": ParagraphStyle("Value", fontName=FONT_BOLD, fontSize=9.5, leading=12.5, textColor=NAVY),
        "value_white": ParagraphStyle("ValueWhite", fontName=FONT_BOLD, fontSize=9.5, leading=12.5, textColor=WHITE),
        "bullet": ParagraphStyle("Bullet", fontName=FONT, fontSize=9.3, leading=13.5, textColor=INK, leftIndent=12,
                                 bulletIndent=0, bulletFontName=FONT_BOLD, bulletColor=ORANGE, bulletFontSize=10, spaceAfter=5),
        "tod": ParagraphStyle("Tod", fontName=FONT_BOLD, fontSize=7.3, leading=9, textColor=ORANGE),
        "credit": ParagraphStyle("Credit", fontName=FONT, fontSize=7, leading=9, textColor=MUTED, spaceAfter=2),
        "caption": ParagraphStyle("Caption", fontName=FONT, fontSize=7.5, leading=9.5, textColor=MUTED),
    }


def _day_route_and_drive(day: Dict[str, Any]) -> Tuple[str, str]:
    route = day.get("route_summary") or (
        f"{day.get('origin_city')} → {day.get('destination_city')}"
        if day.get("origin_city") and day.get("destination_city") else "Leisure day"
    )
    hours = day.get("driving_hours")
    drive = f"Allow {hours} hr" if hours else "No driving"
    return route, drive


def _activity_flowables(acts: List[Dict[str, Any]], st: Dict[str, ParagraphStyle], day_no: int) -> List[Flowable]:
    out: List[Flowable] = []
    if not acts:
        out.append(Paragraph("Free time to explore at your own pace.", st["body"]))
        return out
    for act in acts:
        parts = []
        if act.get("time_of_day"):
            parts.append(f'<font name="{FONT_BOLD}" size="7.3" color="#C94D3C">{_e(str(act["time_of_day"]).upper())}</font>&nbsp;&nbsp;')
        parts.append(f"<b>{_e(act.get('title') or '')}</b>")
        if act.get("description"):
            parts.append(f'<br/><font color="#6B7280" size="8.8">{_e(act["description"])}</font>')
        out.append(Paragraph("".join(parts), st["bullet"], bulletText="•"))
    return out


def _photo_pair(paths: List[Tuple[Path, str]], content_w: float, st: Dict[str, ParagraphStyle]) -> Optional[Table]:
    if not paths:
        return None
    cell_w = content_w / len(paths)
    cells = []
    for path, caption in paths:
        cells.append([
            CroppedImage(path, cell_w - 4 * mm, 40 * mm, radius=1.5 * mm),
            Paragraph(_e(caption), st["caption"]) if caption else Spacer(1, 2),
        ])
    tbl = Table([[c[0] for c in cells], [c[1] for c in cells]], colWidths=[cell_w] * len(paths))
    tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                             ("TOPPADDING", (0, 0), (-1, -1), 0)]))
    return tbl


def _truncate(text: str, limit: int) -> str:
    """Shorten at a word boundary, adding an ellipsis only when something was cut."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def _bullets(items: List[str], st: Dict[str, ParagraphStyle], mark: str = "•") -> List[Flowable]:
    return [Paragraph(_e(item), st["bullet"], bulletText=mark) for item in items if str(item).strip()]


def _two_column_bullets(items: List[str], content_w: float, st: Dict[str, ParagraphStyle]) -> Optional[Table]:
    items = [i for i in items if str(i).strip()]
    if not items:
        return None
    half = (len(items) + 1) // 2
    tbl = Table([[_bullets(items[:half], st), _bullets(items[half:], st)]], colWidths=[content_w / 2, content_w / 2])
    tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    return tbl


def _tip_box(tip: str, content_w: float, st: Dict[str, ParagraphStyle]) -> Table:
    box = Table([[Paragraph(f'<font name="{FONT_BOLD}" color="#C94D3C">LOCAL TIP</font>&nbsp;&nbsp;{_e(tip)}', st["body"])]],
                colWidths=[content_w])
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF6EC")),
        ("LINEBEFORE", (0, 0), (0, -1), 2.5, ORANGE),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return box


def _photo_mosaic(paths: List[Path], content_w: float, height: float) -> Optional[Table]:
    """A row of up to three photos with small gaps."""
    paths = paths[:3]
    if len(paths) < 2:
        return None
    gap = 3 * mm
    cell_w = (content_w - gap * (len(paths) - 1)) / len(paths)
    tbl = Table([[CroppedImage(p, cell_w, height, radius=1.5 * mm) for p in paths]],
                colWidths=[cell_w + (gap if i < len(paths) - 1 else 0) for i in range(len(paths))])
    tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                             ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return tbl


def _mosaic_photos(ctx: Dict[str, Any]) -> List[Path]:
    """Three different day photos spread across the trip, for the overview page."""
    picks: List[Path] = []
    numbers = sorted(ctx["day_photos"])
    if not numbers:
        return picks
    for frac in (0.2, 0.5, 0.85):
        n = numbers[min(len(numbers) - 1, int(len(numbers) * frac))]
        for path, _caption in ctx["day_photos"][n]:
            if path not in picks and path != ctx.get("hero"):
                picks.append(path)
                break
    return picks


def _overview_block(ctx: Dict[str, Any], st: Dict[str, ParagraphStyle], heading: str) -> List[Flowable]:
    """Trip introduction and highlights written by the AI during the chat."""
    content_w = ctx["content_w"]
    out: List[Flowable] = []
    if ctx.get("overview"):
        out.append(Paragraph(_e(ctx["overview"]), ParagraphStyle("Intro", parent=st["body"], fontSize=10.2, leading=15.5)))
    highlights = _two_column_bullets(ctx.get("trip_highlights") or [], content_w, st)
    if highlights:
        out.append(Paragraph(heading, st["h2"]))
        out.append(highlights)
    mosaic = _photo_mosaic(_mosaic_photos(ctx), content_w, 38 * mm)
    if mosaic:
        out.append(Spacer(1, 8))
        out.append(mosaic)
    return out


def _day_details(day: Dict[str, Any], ctx: Dict[str, Any], st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    """Highlights and local tip for one day (from the chat), placed under the day summary."""
    out: List[Flowable] = []
    highlights = [h for h in day.get("highlights") or [] if str(h).strip()]
    if highlights:
        out.append(Paragraph("DAY HIGHLIGHTS", st["section"]))
        out.extend(_bullets(highlights, st))
    return out


def _advice_sections(ctx: Dict[str, Any], st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    """'Good to know' and 'Our suggestions' from the chat, for the package page."""
    content_w = ctx["content_w"]
    head = st["section"] if ctx["style"] == "thailand" else st["h2"]
    out: List[Flowable] = []
    good = ctx.get("good_to_know") or []
    if good:
        tbl = _two_column_bullets(good, content_w, st)
        if tbl:
            out.append(KeepTogether([Paragraph("GOOD TO KNOW BEFORE YOU GO", head), tbl]))
    ideas = ctx.get("suggestions") or []
    if ideas:
        box = Table([[_bullets(ideas, st, "+")]], colWidths=[content_w])
        box.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LINEBEFORE", (0, 0), (0, -1), 2.5, NAVY),
            ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
            ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        out.append(KeepTogether([Paragraph("OUR SUGGESTIONS FOR YOUR TRIP", head), box,
                                 Paragraph("Optional extras are quoted separately on request.", st["small"])]))
    return out


def _credits_block(credits: List[str], st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    if not credits:
        return []
    out: List[Flowable] = [Paragraph("PHOTO CREDITS", ParagraphStyle("CreditHead", parent=st["section"], alignment=0))]
    for line in credits:
        out.append(Paragraph(_e(line), st["credit"]))
    out.append(Paragraph("Photographs illustrate destinations; seasonal scenery may differ. Photos cropped to fit.", st["credit"]))
    return out


def _booking_terms_box(content_w: float, st: Dict[str, ParagraphStyle]) -> Table:
    text = (
        "This itinerary is a proposal and does not confirm reservations. Hotel, transport and attraction availability, "
        "timings and prices are subject to the final quotation. Written confirmation and payment are required to secure "
        "services. Cancellation and refund conditions follow the booked suppliers' terms. All unconfirmed bookings are "
        "marked 'To be confirmed.'"
    )
    box = Table([[Paragraph("<b>BOOKING TERMS</b>", st["section"])], [Paragraph(_e(text), st["small"])]], colWidths=[content_w])
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return box


def _build_europe_story(ctx: Dict[str, Any], st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    content_w = ctx["content_w"]
    days = ctx["days"]
    story: List[Flowable] = []

    # --- Overview (tour highlights)
    story.append(Paragraph(_e(ctx["title_upper"]), st["h_title"]))
    story.append(Paragraph(_e(ctx["subtitle"]), st["sub"]))
    if ctx["hero"]:
        story.append(PhotoBanner(ctx["hero"], content_w, 70 * mm, radius=1.5 * mm))
        story.append(Spacer(1, 8))
    story.extend(_overview_block(ctx, st, "TRIP HIGHLIGHTS"))

    if days:
        story.append(Paragraph("YOUR JOURNEY DAY BY DAY", st["h2"]))
        for idx, day in enumerate(days):
            city = (day.get("destination_city") or "").upper()
            summary = _truncate(day.get("summary") or "", 230)
            text = [
                Paragraph(_e((day.get("title") or f"Day {idx + 1}").upper()), ParagraphStyle(
                    "HlTitle", fontName=FONT_NARROW_BOLD, fontSize=14, leading=17, textColor=NAVY)),
                Paragraph(_e(city), ParagraphStyle("HlKick", fontName=FONT_BOLD, fontSize=7.8, leading=10, textColor=ORANGE, spaceBefore=2)),
                Paragraph(_e(summary), ParagraphStyle("HlBody", parent=st["body"], fontSize=8.8, leading=12)),
            ]
            row = Table([[NumberBadge(f"{idx + 1:02d}"), text]], colWidths=[16 * mm, content_w - 16 * mm])
            row.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
            ]))
            story.append(row)

    accommodations = ctx["accommodations"]
    if accommodations:
        story.append(Paragraph("ACCOMMODATION", st["h2"]))
        story.append(_accommodation_table(accommodations, content_w, st))
        story.append(Paragraph("Hotel options are subject to availability. Parking and optional extras are quoted separately.", st["small"]))

    # --- Day pages
    stops = ctx["stops"]
    for idx, day in enumerate(days):
        story.append(PageBreak())
        day_no = int(day.get("day_number") or idx + 1)
        title = (day.get("title") or f"Day {day_no}").upper()
        day_photos = ctx["day_photos"].get(day_no, [])
        hero_path = day_photos[0][0] if day_photos else None
        story.append(PhotoBanner(hero_path, content_w, 56 * mm, tag=f"DAY {day_no:02d}", title=title, radius=1.5 * mm))
        story.append(Spacer(1, 8))

        city = day.get("destination_city")
        current = stops.index(city) if city in stops else 0
        if len(stops) > 1:
            story.append(RouteStrip(stops, current, content_w))
            story.append(Spacer(1, 6))

        route, drive = _day_route_and_drive(day)
        overnight = day.get("destination_city") or "-"
        meals = day.get("meals") or "Own arrangements"
        info = Table(
            [
                [Paragraph("ROUTE", st["label_white"]), Paragraph("DRIVING TIME", st["label_white"])],
                [Paragraph(_e(route), st["value_white"]), Paragraph(_e(drive), st["value_white"])],
                [Paragraph("OVERNIGHT", st["label_white"]), Paragraph("MEALS", st["label_white"])],
                [Paragraph(_e(overnight), st["value_white"]), Paragraph(_e(meals), st["value_white"])],
            ],
            colWidths=[content_w * 0.68, content_w * 0.32],
        )
        info.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), NAVY),
            ("LEFTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, 0), 8),
            ("TOPPADDING", (0, 2), (-1, 2), 7), ("LINEABOVE", (0, 2), (-1, 2), 0.4, colors.HexColor("#3A4577")),
            ("BOTTOMPADDING", (0, -1), (-1, -1), 9),
        ]))
        story.append(info)

        if day.get("summary"):
            story.append(Spacer(1, 8))
            story.append(Paragraph(_e(day["summary"]), st["body"]))
        story.extend(_day_details(day, ctx, st))

        story.append(Paragraph(f"YOUR DAY {day_no} ACTIVITIES", st["section"]))
        acts = _activity_flowables(day.get("activities") or [], st, day_no)
        if day.get("tip"):
            # The tip moves with the last activity, so it never sits alone on a page.
            acts[-1:] = [KeepTogether(acts[-1:] + [Spacer(1, 6), _tip_box(day["tip"], content_w, st)])]
        story.extend(acts)

        extra = day_photos[1:3]
        pair = _photo_pair(extra, content_w, st)
        if pair:
            # Only when it fits on the day's page: a photo alone on an extra page looks unfinished.
            story.append(Spacer(1, 12))
            story.append(FitOrSkip(pair))

    # --- Package page
    story.append(PageBreak())
    story.append(Paragraph("PACKAGE INCLUSIONS &amp; EXCLUSIONS", st["h_title"]))
    story.append(Paragraph("Proposed arrangements, subject to the final quotation and booking confirmation.", st["sub"]))
    if ctx["hero"]:
        story.append(PhotoBanner(ctx["hero"], content_w, 44 * mm, radius=1.5 * mm))
        story.append(Spacer(1, 8))
    story.extend(_inclusion_icons(ctx, content_w))
    story.extend(_inc_exc_columns(ctx, content_w, st))
    story.extend(_transport_and_info(ctx, st, content_w))
    story.extend(_advice_sections(ctx, st))
    story.append(Spacer(1, 10))
    story.append(KeepTogether([_booking_terms_box(content_w, st)]))
    story.extend(_credits_block(ctx["credits"], st))
    return story


def _accommodation_table(accommodations: List[Dict[str, Any]], content_w: float, st: Dict[str, ParagraphStyle]) -> Table:
    rows = [[Paragraph(h, st["cell_head"]) for h in ("OPTION", "CITY", "HOTEL", "CATEGORY", "NIGHTS")]]
    for idx, acc in enumerate(accommodations, start=1):
        rows.append([
            Paragraph(f"{idx}", st["cell_bold"]),
            Paragraph(_e(acc.get("location") or "-"), st["cell"]),
            Paragraph(_e(acc.get("hotel_name") or "To be confirmed."), st["cell_bold"]),
            Paragraph(_e(acc.get("hotel_category") or "-"), st["cell"]),
            Paragraph(_e(acc.get("nights", "")), st["cell"]),
        ])
    tbl = Table(rows, colWidths=[16 * mm, 32 * mm, 72 * mm, 30 * mm, content_w - 150 * mm], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE),
    ]
    for r in range(2, len(rows), 2):
        style.append(("BACKGROUND", (0, r), (-1, r), SOFT))
    tbl.setStyle(TableStyle(style))
    return tbl


def _inc_exc_columns(ctx: Dict[str, Any], content_w: float, st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    inc = [Paragraph("PROPOSED INCLUSIONS", st["h2"])]
    for item in ctx["inclusions"] or ["To be confirmed."]:
        inc.append(Paragraph(_e(item), st["bullet"], bulletText="•"))
    exc = [Paragraph("EXCLUSIONS", st["h2"])]
    for item in ctx["exclusions"] or ["Unless expressly included in the quotation."]:
        exc.append(Paragraph(_e(item), st["bullet"], bulletText="•"))
    two = Table([[inc, exc]], colWidths=[content_w * 0.5, content_w * 0.5])
    two.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 14), ("LEFTPADDING", (1, 0), (1, 0), 14),
        ("LINEBEFORE", (1, 0), (1, 0), 0.6, LINE),
    ]))
    return [two]


def _transport_and_info(ctx: Dict[str, Any], st: Dict[str, ParagraphStyle], content_w: float) -> List[Flowable]:
    out: List[Flowable] = []
    if ctx["transportations"]:
        out.append(Paragraph("YOUR TRANSPORT", st["section"] if ctx["style"] == "thailand" else st["h2"]))
        for tr in ctx["transportations"]:
            out.append(Paragraph(f"<b>{_e(tr.get('mode') or 'Transport')}</b> — {_e(tr.get('details') or 'To be confirmed.')}",
                                 st["bullet"], bulletText="•"))
            if tr.get("cross_border_notes"):
                out.append(Paragraph(_e(tr["cross_border_notes"]), st["small"]))
    if ctx["important_info"]:
        out.append(Paragraph("IMPORTANT TRAVEL INFORMATION", st["section"] if ctx["style"] == "thailand" else st["h2"]))
        box = Table([[Paragraph(_e(ctx["important_info"]), st["body"])]], colWidths=[content_w])
        box.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LEFTPADDING", (0, 0), (-1, -1), 12),
            ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 10),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 10), ("LINEBEFORE", (0, 0), (0, -1), 2.5, ORANGE),
        ]))
        out.append(box)
    return out


def _build_thailand_story(ctx: Dict[str, Any], st: Dict[str, ParagraphStyle]) -> List[Flowable]:
    content_w = ctx["content_w"]
    days = ctx["days"]
    story: List[Flowable] = []

    # --- Overview
    story.append(Paragraph("YOUR HOLIDAY OVERVIEW", st["kicker"]))
    story.append(Paragraph(_e(ctx["title"]), st["h_title"]))
    story.append(Paragraph(_e(ctx["subtitle"]), st["sub"]))
    if ctx["hero"]:
        story.append(CroppedImage(ctx["hero"], content_w, 58 * mm, radius=2 * mm))
        story.append(Spacer(1, 6))
    story.extend(_overview_block(ctx, st, "Trip highlights"))
    if ctx["accommodations"]:
        story.append(Paragraph("Your accommodation", st["h2"]))
        story.append(_accommodation_table(ctx["accommodations"], content_w, st))
        story.append(Paragraph("Hotel options are subject to availability. Parking and optional extras are quoted separately.", st["small"]))
    if days:
        story.append(Paragraph("Your journey at a glance", st["h2"]))
        rows = []
        for d in days:
            route = d.get("route_summary") or ""
            html = f"<b>{_e(d.get('title') or '')}</b>"
            if route:
                html += f'<br/><font color="#6B7280" size="8">{_e(route)}</font>'
            rows.append([Paragraph(f"{int(d.get('day_number', 0)):02d}", ParagraphStyle(
                "Num", fontName=FONT_BOLD, fontSize=10, leading=13, textColor=ORANGE)), Paragraph(html, st["cell"])])
        tbl = Table(rows, colWidths=[14 * mm, content_w - 14 * mm])
        tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
        ]))
        story.append(tbl)

    # --- Day pages
    for idx, day in enumerate(days):
        story.append(PageBreak())
        day_no = int(day.get("day_number") or idx + 1)
        date_label = day.get("date_label")
        story.append(Paragraph(f"DAY {day_no:02d}" + (f"  ·  {date_label}" if date_label else ""), st["kicker"]))
        story.append(Paragraph(_e((day.get("title") or f"Day {day_no}").upper()), st["h_day"]))
        day_photos = ctx["day_photos"].get(day_no, [])
        if day_photos:
            story.append(CroppedImage(day_photos[0][0], content_w, 52 * mm, radius=2 * mm))
            story.append(Spacer(1, 8))

        route, drive = _day_route_and_drive(day)
        info = Table(
            [[Paragraph("ROUTE", st["label"]), Paragraph("ESTIMATED DRIVE", st["label"]), Paragraph("STAYING AT", st["label"])],
             [Paragraph(_e(route), st["value"]), Paragraph(_e(drive), st["value"]),
              Paragraph(_e(day.get("hotel_name") or "To be confirmed."), st["value"])]],
            colWidths=[content_w * 0.42, content_w * 0.22, content_w * 0.36],
        )
        info.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, 0), 9),
            ("BOTTOMPADDING", (0, -1), (-1, -1), 9), ("LINEBEFORE", (1, 0), (2, -1), 0.6, LINE),
        ]))
        story.append(info)
        overnight = day.get("destination_city") or ""
        meals = day.get("meals") or "Own arrangements"
        bits = []
        if overnight:
            bits.append(f"<b>OVERNIGHT</b>&nbsp;&nbsp;{_e(overnight)}")
        bits.append(f"<b>MEALS</b>&nbsp;&nbsp;{_e(meals)}")
        strip = Table([[Paragraph("&nbsp;&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;&nbsp;".join(bits), st["cell"])]], colWidths=[content_w])
        strip.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("LINEBELOW", (0, 0), (-1, 0), 1.2, ORANGE),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(strip)
        if day.get("summary"):
            story.append(Spacer(1, 10))
            story.append(Paragraph(_e(day["summary"]), st["body"]))
        story.extend(_day_details(day, ctx, st))
        story.append(Paragraph(f"YOUR DAY {day_no} ACTIVITIES", st["section"]))
        acts = _activity_flowables(day.get("activities") or [], st, day_no)
        if day.get("tip"):
            # The tip moves with the last activity, so it never sits alone on a page.
            acts[-1:] = [KeepTogether(acts[-1:] + [Spacer(1, 6), _tip_box(day["tip"], content_w, st)])]
        story.extend(acts)

        pair = _photo_pair(day_photos[1:3], content_w, st)
        if pair:
            # Only when it fits on the day's page: a photo alone on an extra page looks unfinished.
            story.append(Spacer(1, 12))
            story.append(FitOrSkip(pair))

    # --- Package page
    story.append(PageBreak())
    story.append(Paragraph("PACKAGE DETAILS", st["kicker"]))
    story.append(Paragraph("What your holiday includes", st["h_title"]))
    story.append(Paragraph("Proposed arrangements, subject to the final quotation and booking confirmation.", st["sub"]))
    if ctx["hero"]:
        story.append(CroppedImage(ctx["hero"], content_w, 36 * mm, radius=2 * mm))
        story.append(Spacer(1, 6))
    story.extend(_inclusion_icons(ctx, content_w))
    inc = [Paragraph("INCLUDED", st["label"])]
    for item in ctx["inclusions"] or ["To be confirmed."]:
        inc.append(Paragraph(_e(item), st["bullet"], bulletText="•"))
    exc = [Paragraph("NOT INCLUDED", st["label"])]
    for item in ctx["exclusions"] or ["Unless expressly included in the quotation."]:
        exc.append(Paragraph(_e(item), st["bullet"], bulletText="–"))
    two = Table([[inc, exc]], colWidths=[content_w * 0.5, content_w * 0.5])
    two.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 14), ("LEFTPADDING", (1, 0), (1, 0), 14),
        ("LINEBEFORE", (1, 0), (1, 0), 0.6, LINE),
    ]))
    story.append(two)
    story.extend(_transport_and_info(ctx, st, content_w))
    story.extend(_advice_sections(ctx, st))
    story.append(Spacer(1, 10))
    story.append(KeepTogether([_booking_terms_box(content_w, st)]))
    story.extend(_credits_block(ctx["credits"], st))
    story.append(Spacer(1, 14))
    thanks = Table(
        [[Paragraph("<b>Thank you for choosing Romford Holidays</b>", ParagraphStyle(
            "Thanks", fontName=FONT, fontSize=11, leading=15, textColor=WHITE, alignment=TA_CENTER))]],
        colWidths=[content_w],
    )
    thanks.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("TOPPADDING", (0, 0), (-1, -1), 14), ("BOTTOMPADDING", (0, 0), (-1, -1), 14)]))
    story.append(FitOrSkip(thanks))
    return story


# --- Public API ------------------------------------------------------------

def style_for_template(template_name: Optional[str]) -> str:
    """Europe destinations use the Euro Drive layout and Europe office number; all others the Thailand layout."""
    return "europe" if (template_name or "").lower() == "europe" else "thailand"


def generate_itinerary_pdf(
    itinerary_dict: Dict[str, Any],
    filename: str,
    template_name: str = "other",
    online_photos: Optional[bool] = None,
) -> Path:
    """Generate the branded, customer-facing Romford Holidays itinerary PDF."""
    output_path = PDF_STORAGE_DIR / filename
    W, H = A4
    content_w = W - 36 * mm
    style = style_for_template(template_name)
    contact = CONTACTS[style]
    online = settings.PDF_ONLINE_IMAGES if online_photos is None else online_photos

    version = itinerary_dict.get("active_version") or {}
    customer = itinerary_dict.get("customer") or {}
    days = version.get("days", []) or []
    accommodations = version.get("accommodations", []) or []
    transportations = version.get("transportations", []) or []

    country = (itinerary_dict.get("destination_country") or "Your Holiday").strip()
    cities = [c.strip() for c in (itinerary_dict.get("destination_cities") or "").split(",") if c.strip()]
    num_days = itinerary_dict.get("num_days") or len(days) or 1
    num_nights = itinerary_dict.get("num_nights")
    if num_nights is None:
        num_nights = max(0, int(num_days) - 1)
    adults = customer.get("adults", 2)
    children = customer.get("children", 0) or 0
    traveller_txt = f"{adults} adult{'s' if adults != 1 else ''}"
    if children:
        traveller_txt += f" · {children} child{'ren' if children != 1 else ''}"

    title = itinerary_dict.get("title") or f"{country} Holiday"
    stops: List[str] = []
    for d in days:
        c = d.get("destination_city")
        if c and c not in stops:
            stops.append(c)
    if not stops:
        stops = cities[:]

    photos = _collect_photos(country, cities, days, online, title, version.get("photo_queries"))
    transport_mode = next((t.get("mode") for t in transportations if t.get("mode")), "")
    self_drive = "self" in transport_mode.lower() or style == "europe"

    ctx: Dict[str, Any] = {
        "style": style,
        "contact": contact,
        "content_w": content_w,
        "title": title,
        "title_upper": title.upper(),
        "subtitle": "  ·  ".join([f"{num_nights} nights / {num_days} days", traveller_txt]),
        "cities": cities,
        "stops": stops,
        "days": days,
        "accommodations": accommodations,
        "transportations": transportations,
        "inclusions": version.get("inclusions") or [],
        "exclusions": version.get("exclusions") or [],
        "important_info": version.get("important_info"),
        "overview": (version.get("overview") or "").strip(),
        "trip_highlights": version.get("trip_highlights") or [],
        "good_to_know": version.get("good_to_know") or [],
        "suggestions": version.get("suggestions") or [],
        "cover_photo": photos["cover"],
        "hero": photos["hero"],
        "day_photos": photos["days"],
        "credits": photos["credits"],
    }
    cities_line = " / ".join(c.upper() for c in cities) if cities else country.upper()
    duration_label = f"{num_nights} NIGHTS / {num_days} DAYS"
    header_text = f"{country.upper()}  /  {num_nights} NIGHTS · {num_days} DAYS" if style == "thailand" else f"EURO DRIVE / {title.upper()}"[:70]

    if style == "europe":
        cover_fn = _draw_europe_cover
        cover_data = {
            "cover_photo": photos["cover"], "title_upper": title.upper(), "duration_label": duration_label,
            "cities_line": "  ·  ".join(cities) if cities else country,
            "stats": [(str(len(stops) or 1), "CITIES"), (f"{num_nights} N / {num_days} D", "NIGHTS / DAYS"),
                      ("SELF-DRIVE" if self_drive else "TRANSFERS", "TRANSPORT")],
            "route_line": "  -  ".join(s.upper() for s in stops) if stops else cities_line,
        }
    else:
        cover_fn = _draw_thailand_cover
        cover_data = {
            "cover_photo": photos["cover"], "country": country.upper(), "cities_line": cities_line,
            "duration_label": duration_label,
            "travellers_line": traveller_txt,
            "contact": contact,
        }

    doc = BaseDocTemplate(
        str(output_path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=30 * mm, bottomMargin=20 * mm,
        title=title, author="Romford Holidays", subject=f"{country} itinerary",
    )
    cover_frame = Frame(0, 0, W, H, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="cover")
    body_frame = Frame(18 * mm, 20 * mm, content_w, BODY_FRAME_HEIGHT, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="body")
    doc.addPageTemplates([
        PageTemplate(id="Cover", frames=[cover_frame], onPage=partial(cover_fn, data=cover_data)),
        PageTemplate(id="Interior", frames=[body_frame], onPage=partial(_draw_interior, data={
            "style": style, "contact": contact, "header_text": header_text})),
    ])

    st = _styles(style)
    story: List[Flowable] = [NextPageTemplate("Interior"), PageBreak()]
    if style == "europe":
        story.extend(_build_europe_story(ctx, st))
    else:
        story.extend(_build_thailand_story(ctx, st))

    doc.build(story)
    return output_path
