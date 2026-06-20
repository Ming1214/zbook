"""
Core library: SQLite operations, metadata extraction, Open Library lookup, notes.
"""
import sqlite3
import os
import re
import json
import hashlib
import time
from pathlib import Path
from datetime import datetime
from typing import Optional

try:
    import fitz  # pymupdf
except ImportError:
    fitz = None

try:
    import requests
except ImportError:
    requests = None

try:
    import ebooklib
    from ebooklib import epub as _epub_mod
except ImportError:
    ebooklib = None
    _epub_mod = None

DEFAULT_LIB_DIR = Path.home() / ".zbook"
DB_NAME = "library.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id               TEXT PRIMARY KEY,
    title            TEXT,
    authors          TEXT,
    year             INTEGER,
    publisher        TEXT,
    isbn             TEXT,
    description      TEXT,
    subjects         TEXT,
    file_path        TEXT,
    file_format      TEXT,
    open_lib_key     TEXT,
    source_url       TEXT,
    tags             TEXT DEFAULT '[]',
    import_date      TEXT,
    read_status      TEXT DEFAULT 'unread',
    current_chapter  INTEGER DEFAULT 0,
    total_chapters   INTEGER DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5(
    id UNINDEXED,
    title,
    authors,
    description,
    subjects,
    content='books',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS books_ai AFTER INSERT ON books BEGIN
    INSERT INTO books_fts(rowid, id, title, authors, description, subjects)
    VALUES (new.rowid, new.id, new.title, new.authors, new.description, new.subjects);
END;

CREATE TRIGGER IF NOT EXISTS books_au AFTER UPDATE ON books BEGIN
    INSERT INTO books_fts(books_fts, rowid, id, title, authors, description, subjects)
    VALUES ('delete', old.rowid, old.id, old.title, old.authors, old.description, old.subjects);
    INSERT INTO books_fts(rowid, id, title, authors, description, subjects)
    VALUES (new.rowid, new.id, new.title, new.authors, new.description, new.subjects);
END;

CREATE TRIGGER IF NOT EXISTS books_ad AFTER DELETE ON books BEGIN
    INSERT INTO books_fts(books_fts, rowid, id, title, authors, description, subjects)
    VALUES ('delete', old.rowid, old.id, old.title, old.authors, old.description, old.subjects);
END;

CREATE TABLE IF NOT EXISTS chapters (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id      TEXT NOT NULL,
    chapter_idx  INTEGER NOT NULL,
    title        TEXT,
    start_page   INTEGER,
    end_page     INTEGER,
    char_offset  INTEGER,
    char_end     INTEGER,
    spine_id     TEXT,
    total_chunks INTEGER DEFAULT 1,
    FOREIGN KEY (book_id) REFERENCES books(id)
);

CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id     TEXT NOT NULL,
    chapter_idx INTEGER,
    content     TEXT NOT NULL,
    note_type   TEXT DEFAULT 'manual',
    created_at  TEXT,
    FOREIGN KEY (book_id) REFERENCES books(id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    id UNINDEXED,
    book_id UNINDEXED,
    content,
    content='notes',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, id, book_id, content)
    VALUES (new.id, new.id, new.book_id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, id, book_id, content)
    VALUES ('delete', old.id, old.id, old.book_id, old.content);
    INSERT INTO notes_fts(rowid, id, book_id, content)
    VALUES (new.id, new.id, new.book_id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, id, book_id, content)
    VALUES ('delete', old.id, old.id, old.book_id, old.content);
END;

CREATE TABLE IF NOT EXISTS config (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


# ---------------------------------------------------------------------------
# Path / connection helpers
# ---------------------------------------------------------------------------

def get_lib_dir() -> Path:
    conn = _get_config_conn()
    row = conn.execute("SELECT value FROM config WHERE key='lib_dir'").fetchone()
    conn.close()
    if row:
        return Path(row[0])
    return DEFAULT_LIB_DIR


def set_lib_dir(path: str):
    p = Path(path).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    conn = _get_config_conn()
    conn.execute("INSERT OR REPLACE INTO config(key, value) VALUES('lib_dir', ?)", (str(p),))
    conn.commit()
    conn.close()


def _get_config_conn():
    config_db = DEFAULT_LIB_DIR / "config.db"
    DEFAULT_LIB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config_db)
    conn.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    return conn


def get_db_path() -> Path:
    return get_lib_dir() / DB_NAME


def get_files_dir() -> Path:
    d = get_lib_dir() / "files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def connect() -> sqlite3.Connection:
    db = get_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# ID generation
# ---------------------------------------------------------------------------

def _book_id(file_path: Optional[str] = None, isbn: Optional[str] = None,
             title: Optional[str] = None) -> str:
    if isbn:
        clean = re.sub(r"[^0-9X]", "", isbn.upper())
        if len(clean) in (10, 13):
            return f"isbn:{clean}"
    if file_path:
        h = hashlib.md5(Path(file_path).read_bytes()).hexdigest()[:12]
        return f"local:{h}"
    if title:
        h = hashlib.md5(title.encode()).hexdigest()[:12]
        return f"title:{h}"
    return f"unknown:{hashlib.md5(os.urandom(8)).hexdigest()[:12]}"


# ---------------------------------------------------------------------------
# Local metadata extraction
# ---------------------------------------------------------------------------

def extract_pdf_metadata(file_path: str) -> dict:
    result = {"title": None, "authors": None, "year": None,
              "description": None, "isbn": None, "missing_fields": []}
    if fitz is None:
        result["missing_fields"] = ["title", "authors", "year"]
        result["error"] = "pymupdf not installed"
        return result
    try:
        doc = fitz.open(file_path)
        meta = doc.metadata

        if meta.get("title", "").strip():
            result["title"] = meta["title"].strip()
        if meta.get("author", "").strip():
            result["authors"] = meta["author"].strip()

        date_str = meta.get("creationDate", "") or meta.get("modDate", "")
        m = re.search(r"D:(\d{4})", date_str)
        if m:
            result["year"] = int(m.group(1))

        # Scan first 3 pages for ISBN and fallback title
        first_text = ""
        for i in range(min(3, len(doc))):
            first_text += doc[i].get_text()

        isbn_m = re.search(
            r"ISBN[:\s-]*(?:97[89][\d\s-]{10,17}|\d[\d\s-]{8,14}[\dX])",
            first_text, re.IGNORECASE
        )
        if isbn_m:
            raw = re.sub(r"[^0-9X]", "", isbn_m.group(0).upper())
            if len(raw) in (10, 13):
                result["isbn"] = raw

        if not result["title"]:
            lines = [l.strip() for l in first_text.split("\n") if l.strip()]
            for line in lines[:10]:
                if len(line) > 10 and not re.match(r"^\d+$", line):
                    result["title"] = line
                    break

        doc.close()
    except Exception as e:
        result["error"] = str(e)

    for field in ["title", "authors", "year"]:
        if not result.get(field):
            result["missing_fields"].append(field)

    return result


def extract_epub_metadata(file_path: str) -> dict:
    result = {"title": None, "authors": None, "year": None,
              "publisher": None, "isbn": None, "description": None,
              "subjects": None, "missing_fields": []}
    if _epub_mod is None:
        result["missing_fields"] = ["title", "authors", "year"]
        result["error"] = "ebooklib not installed"
        return result
    try:
        book = _epub_mod.read_epub(file_path, options={"ignore_ncx": True})

        def _first(meta_list):
            if meta_list:
                val = meta_list[0]
                return val[0] if isinstance(val, tuple) else val
            return None

        result["title"] = _first(book.get_metadata("DC", "title"))
        creators = book.get_metadata("DC", "creator")
        if creators:
            result["authors"] = ", ".join(
                c[0] if isinstance(c, tuple) else c for c in creators
            )
        date_raw = _first(book.get_metadata("DC", "date"))
        if date_raw:
            m = re.search(r"\d{4}", str(date_raw))
            if m:
                result["year"] = int(m.group(0))
        pub = _first(book.get_metadata("DC", "publisher"))
        result["publisher"] = pub

        desc = _first(book.get_metadata("DC", "description"))
        if desc:
            result["description"] = re.sub(r"\s+", " ", str(desc)).strip()[:1000]

        subjects = book.get_metadata("DC", "subject")
        if subjects:
            result["subjects"] = ", ".join(
                s[0] if isinstance(s, tuple) else s for s in subjects
            )[:500]

        for ident in book.get_metadata("DC", "identifier"):
            val = ident[0] if isinstance(ident, tuple) else ident
            attrs = ident[1] if isinstance(ident, tuple) and len(ident) > 1 else {}
            scheme = str(attrs.get("opf:scheme", "")).lower()
            if "isbn" in scheme or re.match(r"97[89]\d{10}", str(val)):
                clean = re.sub(r"[^0-9X]", "", str(val).upper())
                if len(clean) in (10, 13):
                    result["isbn"] = clean
                    break
    except Exception as e:
        result["error"] = str(e)

    for field in ["title", "authors", "year"]:
        if not result.get(field):
            result["missing_fields"].append(field)

    return result


def extract_txt_metadata(file_path: str) -> dict:
    result = {"title": None, "authors": None, "year": None, "missing_fields": []}
    stem = Path(file_path).stem
    result["title"] = stem.replace("_", " ").replace("-", " ").strip()
    result["missing_fields"] = ["authors", "year"]
    return result


def extract_metadata(file_path: str, fmt: str) -> dict:
    if fmt == "pdf":
        return extract_pdf_metadata(file_path)
    if fmt == "epub":
        return extract_epub_metadata(file_path)
    if fmt in ("txt", "mobi"):
        return extract_txt_metadata(file_path)
    return {"title": None, "authors": None, "year": None, "missing_fields": ["title", "authors", "year"]}


# ---------------------------------------------------------------------------
# Open Library lookup
# ---------------------------------------------------------------------------

def lookup_open_library(isbn: Optional[str] = None, title: Optional[str] = None,
                        author: Optional[str] = None) -> dict:
    if requests is None:
        return {}
    headers = {"User-Agent": "zbook/1.0 (personal reading tool)"}

    if isbn:
        clean = re.sub(r"[^0-9X]", "", isbn.upper())
        try:
            resp = requests.get(
                f"https://openlibrary.org/isbn/{clean}.json",
                headers=headers, timeout=15, allow_redirects=True
            )
            if resp.status_code == 200:
                return _parse_ol_edition(resp.json(), headers)
        except Exception:
            pass

    # Fall back to title/author search
    params: dict = {"limit": 3}
    if title:
        params["title"] = title
    if author:
        params["author"] = author
    if not params.get("title") and not params.get("author"):
        return {}
    try:
        resp = requests.get(
            "https://openlibrary.org/search.json",
            params=params, headers=headers, timeout=15
        )
        resp.raise_for_status()
        docs = resp.json().get("docs", [])
        if docs:
            return _parse_ol_doc(docs[0], headers)
    except Exception:
        pass
    return {}


def _parse_ol_edition(data: dict, headers: dict) -> dict:
    result: dict = {}
    result["title"] = data.get("title")
    result["publisher"] = (data.get("publishers") or [""])[0] or None
    result["open_lib_key"] = data.get("key")
    result["source_url"] = f"https://openlibrary.org{data.get('key', '')}"

    isbns = data.get("isbn_13") or data.get("isbn_10") or []
    if isbns:
        result["isbn"] = isbns[0]

    publish_date = data.get("publish_date", "")
    m = re.search(r"\d{4}", str(publish_date))
    if m:
        result["year"] = int(m.group(0))

    desc = data.get("description")
    if isinstance(desc, dict):
        desc = desc.get("value", "")
    if desc:
        result["description"] = str(desc)[:1000]

    subjects = data.get("subjects", [])
    if subjects:
        result["subjects"] = ", ".join(subjects[:10])

    # Resolve authors
    author_refs = data.get("authors", [])
    author_names = []
    for ref in author_refs[:3]:
        key = ref.get("key", "")
        name = _resolve_ol_author(key, headers)
        if name:
            author_names.append(name)
        time.sleep(0.3)
    if author_names:
        result["authors"] = ", ".join(author_names)

    return result


def _parse_ol_doc(doc: dict, headers: dict) -> dict:
    result: dict = {}
    result["title"] = doc.get("title")
    names = doc.get("author_name") or []
    if names:
        result["authors"] = ", ".join(names[:3])
    result["year"] = doc.get("first_publish_year")
    isbns = doc.get("isbn") or []
    if isbns:
        for candidate in isbns:
            clean = re.sub(r"[^0-9X]", "", candidate.upper())
            if len(clean) == 13:
                result["isbn"] = clean
                break
        if not result.get("isbn") and isbns:
            result["isbn"] = re.sub(r"[^0-9X]", "", isbns[0].upper())
    subjects = doc.get("subject") or []
    if subjects:
        result["subjects"] = ", ".join(subjects[:10])
    key = doc.get("key", "")
    result["open_lib_key"] = key
    result["source_url"] = f"https://openlibrary.org{key}"
    return result


def _resolve_ol_author(key: str, headers: dict) -> Optional[str]:
    if not key:
        return None
    try:
        resp = requests.get(
            f"https://openlibrary.org{key}.json",
            headers=headers, timeout=10
        )
        if resp.status_code == 200:
            return resp.json().get("name")
    except Exception:
        pass
    return None


def enrich_metadata(base: dict) -> dict:
    """Enrich base metadata with Open Library data. Local fields win on conflicts."""
    ol = lookup_open_library(
        isbn=base.get("isbn"),
        title=base.get("title"),
        author=base.get("authors"),
    )
    if not ol:
        return base
    merged = dict(ol)
    merged.update({k: v for k, v in base.items() if v is not None and k != "missing_fields"})
    return merged


# ---------------------------------------------------------------------------
# Book CRUD
# ---------------------------------------------------------------------------

def add_book(file_path: Optional[str] = None, metadata: Optional[dict] = None,
             tags: Optional[list] = None) -> dict:
    if metadata is None:
        metadata = {}

    isbn = metadata.get("isbn")
    pid = _book_id(file_path=file_path, isbn=isbn, title=metadata.get("title"))

    conn = connect()
    existing = conn.execute("SELECT * FROM books WHERE id=?", (pid,)).fetchone()
    if existing:
        conn.close()
        return {"status": "duplicate", "book": dict(existing)}

    fmt = metadata.get("file_format", "")
    record = {
        "id": pid,
        "title": metadata.get("title"),
        "authors": metadata.get("authors"),
        "year": metadata.get("year"),
        "publisher": metadata.get("publisher"),
        "isbn": isbn,
        "description": metadata.get("description"),
        "subjects": metadata.get("subjects"),
        "file_path": str(Path(file_path).resolve()) if file_path else None,
        "file_format": fmt,
        "open_lib_key": metadata.get("open_lib_key"),
        "source_url": metadata.get("source_url"),
        "tags": json.dumps(tags or []),
        "import_date": datetime.now().isoformat(),
        "read_status": "unread",
        "current_chapter": 0,
        "total_chapters": 0,
    }

    conn.execute(
        """INSERT INTO books
           (id, title, authors, year, publisher, isbn, description, subjects,
            file_path, file_format, open_lib_key, source_url, tags,
            import_date, read_status, current_chapter, total_chapters)
           VALUES
           (:id, :title, :authors, :year, :publisher, :isbn, :description, :subjects,
            :file_path, :file_format, :open_lib_key, :source_url, :tags,
            :import_date, :read_status, :current_chapter, :total_chapters)""",
        record,
    )
    conn.commit()
    conn.close()
    return {"status": "added", "book": record}


def get_book(book_id: str) -> Optional[dict]:
    conn = connect()
    row = conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_book(book_id: str, fields: dict):
    conn = connect()
    set_clause = ", ".join(f"{k}=?" for k in fields)
    values = list(fields.values()) + [book_id]
    conn.execute(f"UPDATE books SET {set_clause} WHERE id=?", values)
    conn.commit()
    conn.close()


def delete_book(book_id: str) -> bool:
    conn = connect()
    cur = conn.execute("DELETE FROM books WHERE id=?", (book_id,))
    conn.execute("DELETE FROM chapters WHERE book_id=?", (book_id,))
    conn.execute("DELETE FROM notes WHERE book_id=?", (book_id,))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def list_books(limit: Optional[int] = 20, status: Optional[str] = None) -> list:
    conn = connect()
    if limit is None:
        if status:
            rows = conn.execute(
                "SELECT * FROM books WHERE read_status=? ORDER BY import_date DESC", (status,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM books ORDER BY import_date DESC").fetchall()
    else:
        if status:
            rows = conn.execute(
                "SELECT * FROM books WHERE read_status=? ORDER BY import_date DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM books ORDER BY import_date DESC LIMIT ?", (limit,)
            ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def search_books(query: str, limit: int = 10) -> list:
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT b.* FROM books b
               JOIN books_fts f ON b.rowid = f.rowid
               WHERE books_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (query, limit),
        ).fetchall()
    except Exception:
        rows = []

    if not rows:
        like = f"%{query}%"
        rows = conn.execute(
            """SELECT * FROM books
               WHERE title LIKE ? OR authors LIKE ? OR description LIKE ? OR subjects LIKE ?
               ORDER BY import_date DESC LIMIT ?""",
            (like, like, like, like, limit),
        ).fetchall()

    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Chapter cache
# ---------------------------------------------------------------------------

def save_chapters(book_id: str, chapters: list):
    conn = connect()
    conn.execute("DELETE FROM chapters WHERE book_id=?", (book_id,))
    for ch in chapters:
        conn.execute(
            """INSERT INTO chapters
               (book_id, chapter_idx, title, start_page, end_page,
                char_offset, char_end, spine_id, total_chunks)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                book_id,
                ch["chapter_idx"],
                ch.get("title"),
                ch.get("start_page"),
                ch.get("end_page"),
                ch.get("char_offset"),
                ch.get("char_end"),
                ch.get("spine_id"),
                ch.get("total_chunks", 1),
            ),
        )
    total = len(chapters)
    conn.execute(
        "UPDATE books SET total_chapters=? WHERE id=?", (total, book_id)
    )
    conn.commit()
    conn.close()


def get_chapters(book_id: str) -> list:
    conn = connect()
    rows = conn.execute(
        "SELECT * FROM chapters WHERE book_id=? ORDER BY chapter_idx", (book_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_chapter(book_id: str, chapter_idx: int) -> Optional[dict]:
    conn = connect()
    row = conn.execute(
        "SELECT * FROM chapters WHERE book_id=? AND chapter_idx=?",
        (book_id, chapter_idx),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_chapter_progress(book_id: str, chapter_idx: int):
    conn = connect()
    conn.execute(
        "UPDATE books SET current_chapter=?, read_status='reading' WHERE id=?",
        (chapter_idx, book_id),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------

def add_note(book_id: str, content: str, chapter_idx: Optional[int] = None,
             note_type: str = "manual") -> dict:
    conn = connect()
    cur = conn.execute(
        "INSERT INTO notes (book_id, chapter_idx, content, note_type, created_at) VALUES (?, ?, ?, ?, ?)",
        (book_id, chapter_idx, content, note_type, datetime.now().isoformat()),
    )
    conn.commit()
    note_id = cur.lastrowid
    conn.close()
    return {"id": note_id, "book_id": book_id, "chapter_idx": chapter_idx, "content": content}


def delete_note(note_id: int) -> bool:
    conn = connect()
    cur = conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def list_notes(book_id: str, chapter_idx: Optional[int] = None) -> list:
    conn = connect()
    if chapter_idx is not None:
        rows = conn.execute(
            "SELECT * FROM notes WHERE book_id=? AND chapter_idx=? ORDER BY created_at",
            (book_id, chapter_idx),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM notes WHERE book_id=? ORDER BY created_at", (book_id,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def search_notes(query: str, limit: int = 20) -> list:
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT n.*, b.title as book_title FROM notes n
               JOIN notes_fts f ON n.id = f.rowid
               JOIN books b ON n.book_id = b.id
               WHERE notes_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (query, limit),
        ).fetchall()
    except Exception:
        rows = []
    if not rows:
        like = f"%{query}%"
        rows = conn.execute(
            """SELECT n.*, b.title as book_title FROM notes n
               JOIN books b ON n.book_id = b.id
               WHERE n.content LIKE ?
               ORDER BY n.created_at DESC LIMIT ?""",
            (like, limit),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def export_notes_markdown(book_id: str) -> str:
    book = get_book(book_id)
    if not book:
        return f"Book {book_id} not found."

    notes = list_notes(book_id)
    chapters = {ch["chapter_idx"]: ch["title"] for ch in get_chapters(book_id)}

    lines = [
        f"# Notes: {book.get('title') or book_id}",
        "",
        f"**Authors**: {book.get('authors') or 'Unknown'}",
        f"**Year**: {book.get('year') or 'Unknown'}",
        f"**ID**: {book_id}",
        "",
        "---",
        "",
    ]
    if not notes:
        lines.append("_No notes yet._")
    else:
        for note in notes:
            ch_idx = note.get("chapter_idx")
            ch_label = f" — Chapter {ch_idx}" if ch_idx is not None else ""
            ch_title = chapters.get(ch_idx, "")
            if ch_title:
                ch_label += f": {ch_title}"
            lines.append(f"## [{note['note_type']}]{ch_label} — {note['created_at'][:16]}")
            lines.append("")
            lines.append(note["content"])
            lines.append("")

    return "\n".join(lines)
