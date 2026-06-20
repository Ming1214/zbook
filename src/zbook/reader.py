"""
Format extraction: TOC, chapter text, chunking, keyword search.
Supports PDF, TXT, EPUB; MOBI is a placeholder.
"""
import re
import os
from pathlib import Path
from typing import Optional

try:
    import fitz  # pymupdf
except ImportError:
    fitz = None

try:
    import ebooklib
    from ebooklib import epub as _epub_mod
    from ebooklib import ITEM_DOCUMENT
except ImportError:
    ebooklib = None
    _epub_mod = None
    ITEM_DOCUMENT = None

CHUNK_SIZE = 8000

# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------

def detect_format(file_path: str) -> str:
    suffix = Path(file_path).suffix.lower()
    mapping = {".pdf": "pdf", ".txt": "txt", ".epub": "epub", ".mobi": "mobi"}
    return mapping.get(suffix, "unknown")


# ---------------------------------------------------------------------------
# TOC extraction
# ---------------------------------------------------------------------------

def extract_toc(file_path: str, fmt: str) -> list:
    if fmt == "pdf":
        return extract_toc_pdf(file_path)
    if fmt == "txt":
        return extract_toc_txt(file_path)
    if fmt == "epub":
        return extract_toc_epub(file_path)
    if fmt == "mobi":
        return extract_toc_mobi(file_path)
    return []


def extract_toc_pdf(file_path: str) -> list:
    if fitz is None:
        return []
    try:
        doc = fitz.open(file_path)
        toc = doc.get_toc()  # [[level, title, page], ...]
        n_pages = len(doc)
        doc.close()
    except Exception:
        return []

    # Use level-1 entries only
    level1 = [(title, page - 1) for level, title, page in toc if level == 1]

    if not level1:
        # Heuristic fallback: scan text for chapter headings
        level1 = _detect_chapters_from_pdf_text(file_path)

    chapters = []
    for i, (title, start_page) in enumerate(level1):
        end_page = (level1[i + 1][1] - 1) if i + 1 < len(level1) else n_pages - 1
        chapters.append({
            "chapter_idx": i,
            "title": title,
            "start_page": max(0, start_page),
            "end_page": max(0, end_page),
        })
    return chapters


def _detect_chapters_from_pdf_text(file_path: str) -> list:
    """Scan full PDF text for chapter-like headings, return [(title, page_0based)] list."""
    if fitz is None:
        return []
    CHAPTER_RE = re.compile(
        r"^(?:chapter|CHAPTER|part|PART)\s+"
        r"(?:\d+|[IVXLCDM]+|one|two|three|four|five|six|seven|eight|nine|ten"
        r"|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
        r"(?:\s*[:\.\-]\s*(.*))?$",
        re.IGNORECASE,
    )
    try:
        doc = fitz.open(file_path)
        results = []
        seen_pages: set = set()
        for page_num, page in enumerate(doc):
            text = page.get_text()
            for line in text.split("\n"):
                line = line.strip()
                m = CHAPTER_RE.match(line)
                if m and page_num not in seen_pages:
                    results.append((line, page_num))
                    seen_pages.add(page_num)
        doc.close()
        return results
    except Exception:
        return []


def extract_toc_txt(file_path: str) -> list:
    CHAPTER_RE = re.compile(
        r"^(?:chapter|CHAPTER|Ch\.?)\s+(?:\d+|[IVXLCDM]+)(?:\s*[:\.\-]\s*(.*))?$",
        re.IGNORECASE | re.MULTILINE,
    )
    ALL_CAPS_RE = re.compile(r"^[A-Z][A-Z\s]{4,59}$")

    try:
        text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    positions = []
    for m in CHAPTER_RE.finditer(text):
        title = m.group(0).strip()
        positions.append((m.start(), title))

    if not positions:
        # Fall back: look for ALL-CAPS lines that could be section titles
        for m in re.finditer(r"^.+$", text, re.MULTILINE):
            line = m.group(0).strip()
            if ALL_CAPS_RE.match(line) and len(line.split()) <= 8:
                positions.append((m.start(), line))

    if len(positions) < 2:
        # Treat whole file as one chapter
        return [{"chapter_idx": 0, "title": "Full Text",
                 "char_offset": 0, "char_end": len(text)}]

    chapters = []
    for i, (offset, title) in enumerate(positions):
        char_end = positions[i + 1][0] if i + 1 < len(positions) else len(text)
        chapters.append({
            "chapter_idx": i,
            "title": title,
            "char_offset": offset,
            "char_end": char_end,
        })
    return chapters


def extract_toc_epub(file_path: str) -> list:
    if _epub_mod is None:
        print("WARNING: ebooklib not installed. Run: pip install ebooklib")
        return []
    try:
        book = _epub_mod.read_epub(file_path, options={"ignore_ncx": True})
    except Exception as e:
        print(f"WARNING: Failed to parse EPUB: {e}")
        return []

    # Build spine id -> position mapping
    spine_items = [item_id for item_id, _ in book.spine]

    # Flatten TOC to depth-1
    toc_links = _flatten_epub_toc(book.toc)

    # Map TOC link href to spine item
    # href may be "chapter01.xhtml" or "chapter01.xhtml#section"
    def _href_to_spine_id(href: str) -> Optional[str]:
        base_href = href.split("#")[0].lstrip("/")
        for item in book.get_items():
            name = item.get_name().lstrip("/")
            if name == base_href or name.endswith("/" + base_href):
                return item.id
        return None

    chapters = []
    if toc_links:
        for i, link in enumerate(toc_links):
            href = getattr(link, "href", "") or ""
            spine_id = _href_to_spine_id(href)
            if spine_id is None and i < len(spine_items):
                spine_id = spine_items[i]
            chapters.append({
                "chapter_idx": i,
                "title": getattr(link, "title", f"Chapter {i}") or f"Chapter {i}",
                "spine_id": spine_id,
            })
    else:
        # No TOC: use spine order
        for i, item_id in enumerate(spine_items):
            chapters.append({
                "chapter_idx": i,
                "title": f"Chapter {i}",
                "spine_id": item_id,
            })

    return chapters


def _flatten_epub_toc(toc_items, depth: int = 0, max_depth: int = 1) -> list:
    result = []
    for item in toc_items:
        if isinstance(item, tuple):
            section, children = item
            result.append(section)
            if depth < max_depth:
                result.extend(_flatten_epub_toc(children, depth + 1, max_depth))
        else:
            result.append(item)
    return result


def extract_toc_mobi(file_path: str) -> list:
    print("MOBI support is not yet implemented.")
    print("To read MOBI files, install Calibre: https://calibre-ebook.com")
    print("Then convert your file: ebook-convert book.mobi book.epub")
    return []


# ---------------------------------------------------------------------------
# Overview text (summary mode)
# ---------------------------------------------------------------------------

def get_book_overview_text(file_path: str, fmt: str, max_chars: int = 60000) -> str:
    if fmt == "pdf":
        return _overview_pdf(file_path, max_chars)
    if fmt == "txt":
        return _overview_txt(file_path, max_chars)
    if fmt == "epub":
        return _overview_epub(file_path, max_chars)
    return "ERROR: unsupported format"


def _overview_pdf(file_path: str, max_chars: int) -> str:
    if fitz is None:
        return "ERROR: pymupdf not installed"
    try:
        doc = fitz.open(file_path)
        pages = len(doc)
        text_parts = []
        for i, page in enumerate(doc):
            t = page.get_text()
            t = re.sub(r"\n{3,}", "\n\n", t)
            t = re.sub(r"[ \t]+", " ", t)
            text_parts.append(f"[Page {i+1}]\n{t.strip()}")
        doc.close()
        full = "\n\n".join(text_parts)
        truncated = False
        if len(full) > max_chars:
            full = full[:max_chars]
            full = full[:full.rfind("\n")]
            truncated = True
        header = f"[{pages} pages"
        if truncated:
            header += f", showing first ~{max_chars//1000}k chars"
        header += "]"
        return f"{header}\n\n{full}"
    except Exception as e:
        return f"ERROR: {e}"


def _overview_txt(file_path: str, max_chars: int) -> str:
    try:
        text = Path(file_path).read_text(encoding="utf-8", errors="replace")
        total = len(text)
        truncated = total > max_chars
        text = text[:max_chars]
        header = f"[{total} chars total"
        if truncated:
            header += f", showing first ~{max_chars//1000}k chars"
        header += "]"
        return f"{header}\n\n{text}"
    except Exception as e:
        return f"ERROR: {e}"


def _overview_epub(file_path: str, max_chars: int) -> str:
    if _epub_mod is None:
        return "ERROR: ebooklib not installed"
    try:
        book = _epub_mod.read_epub(file_path, options={"ignore_ncx": True})
        parts = []
        total_chars = 0
        for item in book.get_items_of_type(ITEM_DOCUMENT):
            if total_chars >= max_chars:
                break
            text = _strip_epub_html(item.get_content().decode("utf-8", errors="replace"))
            parts.append(text)
            total_chars += len(text)
        full = "\n\n".join(parts)
        truncated = len(full) > max_chars
        full = full[:max_chars]
        header = f"[EPUB, ~{total_chars} chars total"
        if truncated:
            header += f", showing first ~{max_chars//1000}k chars"
        header += "]"
        return f"{header}\n\n{full}"
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Chapter text extraction
# ---------------------------------------------------------------------------

def get_chapter_text(file_path: str, fmt: str, chapter: dict) -> str:
    if fmt == "pdf":
        return get_chapter_text_pdf(
            file_path,
            chapter.get("start_page", 0),
            chapter.get("end_page", 0),
        )
    if fmt == "txt":
        return get_chapter_text_txt(
            file_path,
            chapter.get("char_offset", 0),
            chapter.get("char_end"),
        )
    if fmt == "epub":
        return get_chapter_text_epub(file_path, chapter.get("spine_id", ""))
    return "ERROR: unsupported format"


def get_chapter_text_pdf(file_path: str, start_page: int, end_page: int) -> str:
    if fitz is None:
        return "ERROR: pymupdf not installed"
    try:
        doc = fitz.open(file_path)
        parts = []
        for i in range(start_page, min(end_page + 1, len(doc))):
            t = doc[i].get_text()
            t = re.sub(r"\n{3,}", "\n\n", t)
            parts.append(t.strip())
        doc.close()
        return "\n\n".join(parts)
    except Exception as e:
        return f"ERROR: {e}"


def get_chapter_text_txt(file_path: str, char_offset: int,
                          char_end: Optional[int] = None) -> str:
    try:
        text = Path(file_path).read_text(encoding="utf-8", errors="replace")
        return text[char_offset:char_end].strip()
    except Exception as e:
        return f"ERROR: {e}"


def get_chapter_text_epub(file_path: str, spine_id: str) -> str:
    if _epub_mod is None:
        return "ERROR: ebooklib not installed"
    try:
        book = _epub_mod.read_epub(file_path, options={"ignore_ncx": True})
        item = book.get_item_with_id(spine_id)
        if item is None:
            return f"ERROR: spine item '{spine_id}' not found"
        html = item.get_content().decode("utf-8", errors="replace")
        return _strip_epub_html(html)
    except Exception as e:
        return f"ERROR: {e}"


def _strip_epub_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html)
    for ent, rep in [
        ("&nbsp;", " "), ("&#160;", " "), ("&amp;", "&"),
        ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'),
        ("&#39;", "'"), ("&apos;", "'"),
    ]:
        text = text.replace(ent, rep)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Chunking (identical pattern to zpaper)
# ---------------------------------------------------------------------------

def get_chapter_chunk(chapter_text: str, chunk_idx: int) -> dict:
    total_chunks = max(1, (len(chapter_text) + CHUNK_SIZE - 1) // CHUNK_SIZE)
    chunk_idx = max(0, min(chunk_idx, total_chunks - 1))
    start = chunk_idx * CHUNK_SIZE
    end = start + CHUNK_SIZE
    return {
        "text": chapter_text[start:end],
        "chunk_idx": chunk_idx,
        "total_chunks": total_chunks,
        "has_more": chunk_idx + 1 < total_chunks,
    }


# ---------------------------------------------------------------------------
# Keyword search
# ---------------------------------------------------------------------------

def _get_full_text(file_path: str, fmt: str) -> str:
    if fmt == "pdf":
        return _overview_pdf(file_path, max_chars=300000)
    if fmt == "txt":
        return _overview_txt(file_path, max_chars=300000)
    if fmt == "epub":
        return _overview_epub(file_path, max_chars=300000)
    return ""


def _fuzzy_match_score(query_tokens: list, window_tokens: list) -> float:
    if not query_tokens:
        return 0.0
    bag: dict = {}
    for t in window_tokens:
        bag[t] = bag.get(t, 0) + 1
    hits = 0
    for t in query_tokens:
        if bag.get(t, 0) > 0:
            hits += 1
            bag[t] -= 1
    return hits / len(query_tokens)


def search_text(file_path: str, fmt: str, query: str,
                context_lines: int = 8, fuzzy_threshold: float = 0.75) -> list:
    raw = _get_full_text(file_path, fmt)
    lines = raw.split("\n")
    query_lower = query.lower()
    query_tokens = re.findall(r"[a-z0-9]+", query_lower)
    window_lines = max(1, (len(query_tokens) // 6) + 2)

    seen_centers: list = []
    matches: list = []

    def _add_match(center_idx: int, score: float):
        if any(abs(center_idx - c) < context_lines for c in seen_centers):
            return
        seen_centers.append(center_idx)
        start = max(0, center_idx - context_lines)
        end = min(len(lines), center_idx + context_lines + 1)
        matches.append({
            "line_number": center_idx + 1,
            "matched_line": lines[center_idx].strip(),
            "context": "\n".join(lines[start:end]),
            "score": round(score, 2),
        })

    # Pass 1: exact substring
    for idx, line in enumerate(lines):
        if query_lower in line.lower():
            _add_match(idx, 1.0)

    # Pass 2: fuzzy
    if not matches:
        for idx in range(len(lines) - window_lines + 1):
            window_text = " ".join(lines[idx: idx + window_lines]).lower()
            window_tokens = re.findall(r"[a-z0-9]+", window_text)
            score = _fuzzy_match_score(query_tokens, window_tokens)
            if score >= fuzzy_threshold:
                center = idx + window_lines // 2
                _add_match(center, score)

    matches.sort(key=lambda m: -m["score"])
    return matches
