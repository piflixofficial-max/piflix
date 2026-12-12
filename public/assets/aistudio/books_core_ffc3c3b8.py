"""
books_core.py - helpers for the PDF Books feature (no Flask / database code in here).

Books live in one folder: PIFLIX_BOOKS_DIR, default ./books next to this file. Drop PDFs in it
(sub-folders are fine) or upload them from the Books page.

Metadata (title, author, page count) and the cover image are read with PyMuPDF when it is
installed, else pypdf. If neither is installed the file name is used as the title and the cover is a
plain text cover drawn with Pillow (same look as the movie fallback poster). Nothing here is required
for reading: the reader page renders the PDF itself in the browser.
"""
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOOKS_DIR = os.environ.get("PIFLIX_BOOKS_DIR", "").strip() or os.path.join(BASE_DIR, "books")
COVER_DIR = os.path.join(BASE_DIR, "metadata", "book_covers")
MAX_UPLOAD_BYTES = 300 * 1024 * 1024          # per PDF

for _d in (BOOKS_DIR, COVER_DIR):
    try:
        os.makedirs(_d, exist_ok=True)
    except OSError:
        pass


def norm_path(p):
    return os.path.normcase(os.path.abspath(p))


def list_pdfs(folder=None):
    """Full paths of every .pdf under the books folder."""
    folder = folder or BOOKS_DIR
    found = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(".pdf") and not name.startswith("."):
                found.append(os.path.join(root, name))
    return found


def is_pdf_header(head):
    return head[:5] == b"%PDF-"


def clean_title(filename):
    base = os.path.splitext(os.path.basename(filename))[0]
    base = re.sub(r"[_]+", " ", base)
    base = re.sub(r"\s+", " ", base).strip()
    return base or "Untitled"


def safe_upload_name(name, folder=None):
    """A safe, unique .pdf file name inside the books folder (keeps unicode letters)."""
    folder = folder or BOOKS_DIR
    name = os.path.basename((name or "").replace("\\", "/"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")
    stem, _ext = os.path.splitext(name)
    stem = (stem or "book")[:150]
    candidate = stem + ".pdf"
    n = 1
    while os.path.exists(os.path.join(folder, candidate)):
        n += 1
        candidate = f"{stem} ({n}).pdf"
    return candidate


def read_info(path):
    """Returns {'title', 'author', 'pages'} (title/author may be '' and pages None when unreadable)."""
    info = {"title": "", "author": "", "pages": None}
    try:
        import fitz                                    # PyMuPDF
        doc = fitz.open(path)
        try:
            if doc.needs_pass:
                return info
            meta = doc.metadata or {}
            info["title"] = (meta.get("title") or "").strip()
            info["author"] = (meta.get("author") or "").strip()
            info["pages"] = doc.page_count
        finally:
            doc.close()
        return _tidy(info)
    except ImportError:
        pass
    except Exception:
        return info
    try:
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            return info
        meta = reader.metadata
        if meta:
            info["title"] = (meta.title or "").strip()
            info["author"] = (meta.author or "").strip()
        info["pages"] = len(reader.pages)
    except Exception:
        pass
    return _tidy(info)


def _tidy(info):
    # Titles such as "Microsoft Word - report.docx" or "untitled" are noise: fall back to the file name
    t = info["title"]
    if re.match(r"^(microsoft word - |untitled|\.|none$)", t, re.I) or len(t) < 2:
        info["title"] = ""
    info["title"] = info["title"][:290]
    info["author"] = info["author"][:190]
    return info


def make_cover(path, dest, title):
    """Write a JPEG cover to dest. Real first page when PyMuPDF works, else a text cover. Returns dest or None."""
    try:
        import fitz
        doc = fitz.open(path)
        try:
            if not doc.needs_pass and doc.page_count:
                page = doc.load_page(0)
                scale = 420.0 / max(page.rect.width, 1)
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                pix.save(dest, jpg_quality=82)
                if os.path.exists(dest) and os.path.getsize(dest) > 500:
                    return dest
        finally:
            doc.close()
    except ImportError:
        pass
    except Exception:
        pass
    try:
        import movie_core                              # reuse its Pillow text poster
        out = movie_core._generate_fallback_poster(title, dest, log=lambda *a, **k: None)
        if out and os.path.exists(out):
            return out
    except Exception:
        pass
    return None


def cover_path_for(book_id):
    return os.path.join(COVER_DIR, f"book_{book_id}.jpg")
