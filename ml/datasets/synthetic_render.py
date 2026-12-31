"""Shared renderer for SYNTHETIC test documents (Phase 11, Stage A).

One drawing description (a :class:`Scene`, in millimetres, y pointing DOWN) can be turned into

* a raster image at any DPI (``render_raster``),
* a *vector* PDF page (``scene_to_pdf_page``): grid lines, traces and text are real PDF path/text objects, and
* a raster PDF page (``raster_pdf_page``): the rendered image embedded losslessly (Flate) or as JPEG (DCT).

This lets later stages be tested against every PDF flavour a real report can arrive in, from the SAME known content.

Safety: everything produced here is synthetic. No real patient data, no network, no dependencies beyond the stdlib and
Pillow. The PDF writer is deliberately minimal (no encryption, no forms, ASCII text only).
"""
from __future__ import annotations

import io
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

RENDER_VERSION = "1.0"
MM_PER_INCH = 25.4
PT_PER_INCH = 72.0

Color = tuple[int, int, int]


@dataclass(frozen=True)
class Line:
    """Open polyline in mm."""
    pts: tuple[tuple[float, float], ...]
    color: Color
    width_mm: float


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float
    fill: Color | None = None
    stroke: Color | None = None
    width_mm: float = 0.2


@dataclass(frozen=True)
class Text:
    """ASCII text; (x_mm, y_mm) is the left end of the BASELINE."""
    x_mm: float
    y_mm: float
    text: str
    size_mm: float
    color: Color = (0, 0, 0)
    bold: bool = False


@dataclass
class Scene:
    width_mm: float
    height_mm: float
    background: Color = (255, 255, 255)
    ops: list = field(default_factory=list)

    def add(self, op) -> None:
        self.ops.append(op)


# --------------------------------------------------------------------------------------------------- fonts / measuring
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "DejaVuSans.ttf",
)
_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
)


def _font(px: float, bold: bool = False):
    size = max(6, int(round(px)))
    for name in (_BOLD_CANDIDATES if bold else _FONT_CANDIDATES):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def text_width_mm(text: str, size_mm: float, bold: bool = False, reference_dpi: int = 200) -> float:
    """Approximate rendered width of ``text`` (used for ground-truth bounding boxes)."""
    scale = reference_dpi / MM_PER_INCH
    f = _font(size_mm * scale, bold)
    return float(f.getlength(text)) / scale


# ------------------------------------------------------------------------------------------------------------ raster
def render_raster(scene: Scene, dpi: int, supersample: int = 2) -> Image.Image:
    """Render to an RGB image of ``round(width_mm*dpi/25.4)`` x ``round(height_mm*dpi/25.4)`` pixels."""
    if dpi < 50 or dpi > 600:
        raise ValueError("dpi must be within 50..600 (bounded memory)")
    ppm = dpi / MM_PER_INCH
    w, h = round(scene.width_mm * ppm), round(scene.height_mm * ppm)
    if w * h > 40_000_000:
        raise ValueError("render would exceed 40 Mpx")
    ss = max(1, int(supersample))
    big = Image.new("RGB", (w * ss, h * ss), scene.background)
    d = ImageDraw.Draw(big)
    k = ppm * ss
    for op in scene.ops:
        if isinstance(op, Line):
            pts = [(x * k, y * k) for x, y in op.pts]
            wpx = max(1, round(op.width_mm * k))
            if len(pts) >= 2:
                d.line(pts, fill=op.color, width=wpx, joint="curve" if wpx > 1 else None)
        elif isinstance(op, Rect):
            box = [op.x0 * k, op.y0 * k, op.x1 * k, op.y1 * k]
            if op.fill is not None:
                d.rectangle(box, fill=op.fill)
            if op.stroke is not None:
                d.rectangle(box, outline=op.stroke, width=max(1, round(op.width_mm * k)))
        elif isinstance(op, Text):
            d.text((op.x_mm * k, op.y_mm * k), op.text, fill=op.color, font=_font(op.size_mm * k, op.bold), anchor="ls")
        else:  # pragma: no cover - programming error
            raise TypeError(f"unknown scene op {type(op)!r}")
    if ss == 1:
        return big
    return big.resize((w, h), Image.LANCZOS)


# ------------------------------------------------------------------------------------------------------------- PDF
@dataclass
class PdfPage:
    width_pt: float
    height_pt: float
    content: bytes
    image: dict | None = None  # {"width","height","data","filter","colorspace"}


def _pdf_escape(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _num(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") or "0"


def scene_to_pdf_page(scene: Scene) -> PdfPage:
    """Vector page: every Line/Rect/Text becomes a genuine PDF path / text object (y flipped to PDF space)."""
    k = PT_PER_INCH / MM_PER_INCH
    H = scene.height_mm
    out: list[str] = []
    bg = scene.background
    out.append(f"{bg[0] / 255:.4f} {bg[1] / 255:.4f} {bg[2] / 255:.4f} rg 0 0 {_num(scene.width_mm * k)} {_num(H * k)} re f")
    for op in scene.ops:
        if isinstance(op, Line):
            c = op.color
            out.append(f"{c[0] / 255:.4f} {c[1] / 255:.4f} {c[2] / 255:.4f} RG {_num(op.width_mm * k)} w 1 J 1 j")
            (x, y), *rest = op.pts
            seg = [f"{_num(x * k)} {_num((H - y) * k)} m"]
            seg += [f"{_num(px * k)} {_num((H - py) * k)} l" for px, py in rest]
            out.append(" ".join(seg) + " S")
        elif isinstance(op, Rect):
            x, y = op.x0 * k, (H - op.y1) * k
            wd, ht = (op.x1 - op.x0) * k, (op.y1 - op.y0) * k
            if op.fill is not None:
                f = op.fill
                out.append(f"{f[0] / 255:.4f} {f[1] / 255:.4f} {f[2] / 255:.4f} rg {_num(x)} {_num(y)} {_num(wd)} {_num(ht)} re f")
            if op.stroke is not None:
                s = op.stroke
                out.append(f"{s[0] / 255:.4f} {s[1] / 255:.4f} {s[2] / 255:.4f} RG {_num(op.width_mm * k)} w "
                           f"{_num(x)} {_num(y)} {_num(wd)} {_num(ht)} re S")
        elif isinstance(op, Text):
            c = op.color
            out.append(f"BT {c[0] / 255:.4f} {c[1] / 255:.4f} {c[2] / 255:.4f} rg /{'F2' if op.bold else 'F1'} "
                       f"{_num(op.size_mm * k)} Tf {_num(op.x_mm * k)} {_num((H - op.y_mm) * k)} Td "
                       f"({_pdf_escape(op.text)}) Tj ET")
    return PdfPage(scene.width_mm * k, H * k, "\n".join(out).encode("latin-1"))


def raster_pdf_page(img: Image.Image, dpi: int, *, jpeg: bool = False, jpeg_quality: int = 85, gray: bool = False) -> PdfPage:
    """Page that is just one embedded image (no text layer), as produced by scanners / print-to-PDF of a bitmap."""
    img = img.convert("L" if gray else "RGB")
    w_pt, h_pt = img.width / dpi * PT_PER_INCH, img.height / dpi * PT_PER_INCH
    if jpeg:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=int(jpeg_quality))
        data, flt = buf.getvalue(), "DCTDecode"
    else:
        data, flt = zlib.compress(img.tobytes(), 6), "FlateDecode"
    content = f"q {_num(w_pt)} 0 0 {_num(h_pt)} 0 0 cm /Im0 Do Q".encode()
    return PdfPage(w_pt, h_pt, content, {
        "width": img.width, "height": img.height, "data": data, "filter": flt,
        "colorspace": "/DeviceGray" if gray else "/DeviceRGB",
    })


def build_pdf(pages: list[PdfPage], *, producer: str = "synthetic-fixture-generator") -> bytes:
    """Assemble a minimal, valid PDF 1.4 (classic xref table). Metadata is synthetic by construction."""
    if not pages:
        raise ValueError("at least one page required")
    objs: dict[int, bytes] = {}
    nxt = [5]  # 1 catalog, 2 pages, 3 F1, 4 F2

    def alloc() -> int:
        n = nxt[0]
        nxt[0] += 1
        return n

    def stream_obj(dict_body: str, data: bytes) -> bytes:
        return f"<< {dict_body} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"

    kids: list[int] = []
    for p in pages:
        res_x = ""
        if p.image is not None:
            im = p.image
            n_im = alloc()
            objs[n_im] = stream_obj(
                f"/Type /XObject /Subtype /Image /Width {im['width']} /Height {im['height']} "
                f"/ColorSpace {im['colorspace']} /BitsPerComponent 8 /Filter /{im['filter']}", im["data"])
            res_x = f"/XObject << /Im0 {n_im} 0 R >>"
        n_c = alloc()
        objs[n_c] = stream_obj("/Filter /FlateDecode", zlib.compress(p.content, 6))
        n_p = alloc()
        objs[n_p] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_num(p.width_pt)} {_num(p.height_pt)}] "
                     f"/Contents {n_c} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> {res_x} >> >>").encode()
        kids.append(n_p)
    n_info = alloc()
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objs[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"
    objs[n_info] = f"<< /Producer ({_pdf_escape(producer)}) >>".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for n in sorted(objs):
        offsets[n] = len(out)
        out += f"{n} 0 obj\n".encode() + objs[n] + b"\nendobj\n"
    xref = len(out)
    size = max(objs) + 1
    out += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for n in range(1, size):
        out += f"{offsets[n]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R /Info {n_info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def write_bytes_safely(path: str | Path, data: bytes) -> Path:
    """Write a fixture without ever overwriting an existing file."""
    p = Path(path)
    with open(p, "xb") as fh:
        fh.write(data)
    return p
