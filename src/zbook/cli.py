"""
zbook CLI — book reading assistant for Claude Code.
Entry point: book <subcommand> [args]
"""
import argparse
import json
import os
import sys
from pathlib import Path
from typing import Optional

from zbook import library as lib
from zbook import reader as rdr

# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

STATUS_ICON = {"unread": "○", "reading": "◑", "finished": "●"}

_EDITABLE_FIELDS = {
    "title", "authors", "year", "publisher", "isbn",
    "description", "subjects", "tags", "file_path",
}


def _resolve_id(arg: str) -> str:
    """Accept a book ID directly or resolve a partial title search."""
    if ":" in arg:
        return arg
    results = lib.search_books(arg, limit=1)
    if results:
        return results[0]["id"]
    print(f"No book found matching '{arg}'.")
    sys.exit(1)


def _fmt_book_line(b: dict) -> str:
    icon = STATUS_ICON.get(b.get("read_status", "unread"), "○")
    year = f" ({b['year']})" if b.get("year") else ""
    authors = f" — {b['authors']}" if b.get("authors") else ""
    fmt = f" [{b.get('file_format', '?').upper()}]" if b.get("file_format") else ""
    return f"{icon} {b['id']}{fmt}  {b.get('title') or '(untitled)'}{year}{authors}"


def _require_file(book: dict) -> str:
    fp = book.get("file_path")
    if not fp or not Path(fp).exists():
        print(f"ERROR: File not found: {fp}")
        print("Update the path with: book edit <id> file_path='/new/path'")
        sys.exit(1)
    return fp


def _sep():
    print("─" * 60)


# ──────────────────────────────────────────────────────────────────────────────
# add
# ──────────────────────────────────────────────────────────────────────────────

def cmd_add(args):
    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else []
    added, dupes, errors = [], [], []

    for src in args.paths:
        result = _add_one(src, tags, lookup=args.lookup)
        if result["status"] == "added":
            added.append(result)
        elif result["status"] == "duplicate":
            dupes.append(result)
        else:
            errors.append(result)

    if len(args.paths) == 1:
        r = (added or dupes or errors)[0]
        if r["status"] == "added":
            b = r["book"]
            missing = r.get("missing", [])
            print(f"Added: {b.get('title') or '(untitled)'}")
            print(f"  ID: {b['id']}")
            if b.get("authors"):
                print(f"  Authors: {b['authors']}")
            if b.get("year"):
                print(f"  Year: {b['year']}")
            if b.get("total_chapters") and int(b.get("total_chapters", 0)) > 0:
                print(f"  Chapters detected: {b['total_chapters']}")
            if missing:
                print(f"  Missing fields: {', '.join(missing)} — use: book edit {b['id']} title='...'")
            print("\nWant me to give you an overview or show the table of contents?")
        elif r["status"] == "duplicate":
            b = r["book"]
            print(f"Already in library: {b.get('title') or b['id']} ({b['id']})")
        else:
            print(f"ERROR: {r.get('error', 'unknown error')}")
        return

    _sep()
    print(f"Imported {len(added)} of {len(args.paths)} books.")
    for r in added:
        b = r["book"]
        print(f"  + {b.get('title') or b['id']} ({b['id']})")
    if dupes:
        print(f"  {len(dupes)} duplicate(s) skipped.")
    if errors:
        print(f"  {len(errors)} failed:")
        for r in errors:
            print(f"    ✗ {r.get('source')} — {r.get('error')}")


def _add_one(src: str, tags: list, lookup: bool = True) -> dict:
    p = Path(src).expanduser().resolve()
    if not p.exists():
        return {"status": "error", "source": src, "error": f"File not found: {p}"}
    if not p.is_file():
        return {"status": "error", "source": src, "error": f"Not a file: {p}"}

    fmt = rdr.detect_format(str(p))
    if fmt == "unknown":
        return {"status": "error", "source": src, "error": f"Unsupported format: {p.suffix}"}

    # Local metadata
    meta = lib.extract_metadata(str(p), fmt)
    meta["file_format"] = fmt

    # Open Library enrichment
    if lookup:
        print(f"Looking up metadata for {p.name}…", end=" ", flush=True)
        enriched = lib.enrich_metadata(meta)
        if enriched.get("title") != meta.get("title") or enriched.get("authors") != meta.get("authors"):
            print("found.")
        else:
            print("not found, using local metadata.")
        meta = enriched
        meta["file_format"] = fmt

    # Pre-cache TOC
    toc = rdr.extract_toc(str(p), fmt)

    result = lib.add_book(str(p), meta, tags)
    if result["status"] == "added" and toc:
        lib.save_chapters(result["book"]["id"], toc)
        lib.update_book(result["book"]["id"], {"total_chapters": len(toc)})
        result["book"]["total_chapters"] = len(toc)

    result["missing"] = meta.get("missing_fields", [])
    return result


# ──────────────────────────────────────────────────────────────────────────────
# list
# ──────────────────────────────────────────────────────────────────────────────

def cmd_list(args):
    limit = None if args.all else args.limit
    books = lib.list_books(limit=limit, status=args.status)
    if not books:
        msg = "Your library is empty."
        if args.status:
            msg = f"No books with status '{args.status}'."
        print(msg)
        return

    _sep()
    for b in books:
        print(_fmt_book_line(b))
    _sep()
    print(f"Total: {len(books)} book(s)")


# ──────────────────────────────────────────────────────────────────────────────
# search
# ──────────────────────────────────────────────────────────────────────────────

def cmd_search(args):
    query = " ".join(args.query)
    results = lib.search_books(query, limit=args.limit)
    if not results:
        print(f"No books found matching '{query}'.")
        return
    _sep()
    for b in results:
        print(_fmt_book_line(b))
    _sep()
    print(f"{len(results)} result(s) for '{query}'")


# ──────────────────────────────────────────────────────────────────────────────
# show
# ──────────────────────────────────────────────────────────────────────────────

def cmd_show(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    notes = lib.list_notes(bid)
    chapters = lib.get_chapters(bid)

    _sep()
    icon = STATUS_ICON.get(book.get("read_status", "unread"), "○")
    print(f"{icon} {book.get('title') or '(untitled)'}")
    if book.get("authors"):
        print(f"  Authors   : {book['authors']}")
    if book.get("year"):
        print(f"  Year      : {book['year']}")
    if book.get("publisher"):
        print(f"  Publisher : {book['publisher']}")
    if book.get("isbn"):
        print(f"  ISBN      : {book['isbn']}")
    print(f"  Format    : {(book.get('file_format') or '?').upper()}")
    print(f"  ID        : {book['id']}")
    if book.get("file_path"):
        print(f"  File      : {book['file_path']}")
    if book.get("source_url"):
        print(f"  Source    : {book['source_url']}")
    tags = json.loads(book.get("tags") or "[]")
    if tags:
        print(f"  Tags      : {', '.join(tags)}")
    print(f"  Chapters  : {book.get('total_chapters', 0)}"
          f"  (current: {book.get('current_chapter', 0)})")
    print(f"  Notes     : {len(notes)}")
    if book.get("description"):
        desc = book["description"][:300]
        if len(book["description"]) > 300:
            desc += "…"
        print(f"\n  {desc}")
    _sep()


# ──────────────────────────────────────────────────────────────────────────────
# delete
# ──────────────────────────────────────────────────────────────────────────────

def cmd_delete(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    title = book.get("title") or bid
    ans = input(f"Delete '{title}' from library? [y/N] ").strip().lower()
    if ans != "y":
        print("Cancelled.")
        return
    lib.delete_book(bid)
    print(f"Deleted: {title}")


# ──────────────────────────────────────────────────────────────────────────────
# edit
# ──────────────────────────────────────────────────────────────────────────────

def cmd_edit(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    fields = {}
    for assignment in args.assignments:
        if "=" not in assignment:
            print(f"Skipping invalid assignment: {assignment}")
            continue
        key, _, val = assignment.partition("=")
        key = key.strip()
        val = val.strip().strip("'\"")
        if key not in _EDITABLE_FIELDS:
            print(f"Unknown field: {key}. Editable: {', '.join(sorted(_EDITABLE_FIELDS))}")
            continue
        if key == "year":
            try:
                val = int(val)
            except ValueError:
                print(f"year must be an integer, got: {val}")
                continue
        fields[key] = val

    if not fields:
        print("No valid fields to update.")
        return

    print("Changes:")
    for k, v in fields.items():
        print(f"  {k}: {book.get(k)!r} → {v!r}")

    lib.update_book(bid, fields)
    print("Updated.")


# ──────────────────────────────────────────────────────────────────────────────
# tag
# ──────────────────────────────────────────────────────────────────────────────

def cmd_tag(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    existing = json.loads(book.get("tags") or "[]")
    new_tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    merged = list(dict.fromkeys(existing + new_tags))
    lib.update_book(bid, {"tags": json.dumps(merged)})
    print(f"Tags updated: {', '.join(merged)}")


# ──────────────────────────────────────────────────────────────────────────────
# status
# ──────────────────────────────────────────────────────────────────────────────

def cmd_status(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)
    lib.update_book(bid, {"read_status": args.status})
    icon = STATUS_ICON.get(args.status, "?")
    print(f"{icon} {book.get('title') or bid} → {args.status}")


# ──────────────────────────────────────────────────────────────────────────────
# progress
# ──────────────────────────────────────────────────────────────────────────────

def cmd_progress(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    total = int(book.get("total_chapters") or 0)
    current = int(book.get("current_chapter") or 0)
    status = book.get("read_status", "unread")
    icon = STATUS_ICON.get(status, "○")

    _sep()
    print(f"{icon} {book.get('title') or bid}")
    print(f"  Status   : {status}")
    if total > 0:
        pct = int(current / total * 100)
        bar_len = 30
        filled = int(bar_len * current / total)
        bar = "█" * filled + "░" * (bar_len - filled)
        print(f"  Progress : [{bar}] {pct}%")
        print(f"  Chapter  : {current} / {total}")
        chapters = lib.get_chapters(bid)
        if chapters and current < len(chapters):
            ch = chapters[current]
            print(f"  Current  : {ch.get('title') or f'Chapter {current}'}")
    else:
        print("  Chapters : not yet extracted (run: book toc <id>)")
    _sep()


# ──────────────────────────────────────────────────────────────────────────────
# toc
# ──────────────────────────────────────────────────────────────────────────────

def cmd_toc(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    fp = _require_file(book)
    fmt = book.get("file_format") or rdr.detect_format(fp)

    print(f"## TOC — {book.get('title') or bid}")
    chapters = rdr.extract_toc(fp, fmt)

    if not chapters:
        print("No table of contents detected.")
        print("INSTRUCTION_FOR_CLAUDE: The book has no detectable TOC. "
              "Tell the user and suggest: book read <id> for a full overview, "
              "or book read <id> --mode chapter --chapter 0 to start from the beginning.")
        return

    # Cache/update chapters in DB
    lib.save_chapters(bid, chapters)
    current = int(book.get("current_chapter") or 0)

    _sep()
    for ch in chapters:
        marker = " ◄" if ch["chapter_idx"] == current else ""
        ch_title = ch.get("title") or f"Chapter {ch['chapter_idx']}"
        print(f"  [{ch['chapter_idx']:3d}] {ch_title}{marker}")
    _sep()
    print(f"Total: {len(chapters)} chapters")
    print()
    print("INSTRUCTION_FOR_CLAUDE: Present the table of contents above to the user. "
          "Ask: 'Which chapter would you like to start with? "
          "I can also give you a full book overview first.'")


# ──────────────────────────────────────────────────────────────────────────────
# read
# ──────────────────────────────────────────────────────────────────────────────

def cmd_read(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    fp = _require_file(book)
    fmt = book.get("file_format") or rdr.detect_format(fp)
    title = book.get("title") or bid

    # ── Summary mode ──────────────────────────────────────────────────────────
    if args.mode == "summary":
        lib.update_book(bid, {"read_status": "reading"})
        print(f"## SUMMARY MODE — {title}")
        print()

        # TOC block
        chapters = lib.get_chapters(bid)
        if not chapters:
            chapters = rdr.extract_toc(fp, fmt)
            if chapters:
                lib.save_chapters(bid, chapters)
        if chapters:
            print("--- TOC START ---")
            for ch in chapters:
                toc_title = ch.get("title") or f"Chapter {ch['chapter_idx']}"
                print(f"[{ch['chapter_idx']}] {toc_title}")
            print("--- TOC END ---")
            print()

        # Full text block
        text = rdr.get_book_overview_text(fp, fmt)
        print("--- BOOK TEXT START ---")
        print(text)
        print("--- BOOK TEXT END ---")
        print()
        print("INSTRUCTION_FOR_CLAUDE: Generate a structured book overview with these sections:\n"
              "**About This Book** — genre, format (textbook / monograph / essay collection), and central premise in 2-3 sentences;\n"
              "**Author & Context** — who wrote it, when, and why it matters;\n"
              "**Main Themes** — 3-5 core ideas or arguments the book develops;\n"
              "**Chapter Breakdown** — use the TOC above to briefly describe what each major part covers;\n"
              "**Who Should Read This** — ideal reader profile and prerequisites.\n"
              "After the overview, ask: \"Want me to read a specific chapter, or start from Chapter 1?\"")
        return

    # ── Chapter mode ──────────────────────────────────────────────────────────
    # No chapter specified: show TOC and let Claude ask the user
    if args.chapter is None:
        chapters = lib.get_chapters(bid)
        if not chapters:
            chapters = rdr.extract_toc(fp, fmt)
            if chapters:
                lib.save_chapters(bid, chapters)
                lib.update_book(bid, {"total_chapters": len(chapters)})

        if not chapters:
            print("No chapters detected. Falling back to summary mode.")
            print("Run: book read", bid)
            return

        print(f"## CHAPTER MODE — {title}")
        print(f"TOTAL SECTIONS: {len(chapters)}")
        print("SECTION LIST:")
        for ch in chapters:
            sec_title = ch.get("title") or f"Chapter {ch['chapter_idx']}"
            print(f"  [{ch['chapter_idx']}] {sec_title}")
        print()
        print("INSTRUCTION_FOR_CLAUDE: Show the chapter list above to the user. "
              "Ask: 'Which chapter would you like to read? "
              "Enter a number (e.g. 0 for the first chapter).'")
        return

    # Chapter specified
    chapter_idx = args.chapter
    chapters = lib.get_chapters(bid)
    if not chapters:
        chapters = rdr.extract_toc(fp, fmt)
        if chapters:
            lib.save_chapters(bid, chapters)
            lib.update_book(bid, {"total_chapters": len(chapters)})

    if not chapters or chapter_idx >= len(chapters):
        print(f"ERROR: Chapter {chapter_idx} not found. "
              f"Total chapters: {len(chapters) if chapters else 0}")
        sys.exit(1)

    chapter = chapters[chapter_idx]
    chapter_text = rdr.get_chapter_text(fp, fmt, chapter)

    if chapter_text.startswith("ERROR:"):
        print(chapter_text)
        sys.exit(1)

    chunk_idx = getattr(args, "chunk", 0)
    chunk = rdr.get_chapter_chunk(chapter_text, chunk_idx)

    lib.update_chapter_progress(bid, chapter_idx)

    ch_title = chapter.get("title") or f"Chapter {chapter_idx}"
    print(f"## CHAPTER READ — {title}")
    print(f"## Chapter [{chapter_idx}/{len(chapters)-1}]: {ch_title}")
    if chunk["total_chunks"] > 1:
        print(f"## Chunk [{chunk['chunk_idx']+1}/{chunk['total_chunks']}]")
    print()
    print("--- CHAPTER TEXT START ---")
    print(chunk["text"])
    print("--- CHAPTER TEXT END ---")
    print()

    if chunk["has_more"]:
        next_chunk = chunk["chunk_idx"] + 1
        print(f"MORE CONTENT: This chapter has {chunk['total_chunks']} chunks total. "
              f"Run `book read {bid} --mode chapter --chapter {chapter_idx} --chunk {next_chunk}` "
              "to read the next part.")
        print()
        print(f"INSTRUCTION_FOR_CLAUDE: This is chunk {chunk['chunk_idx']+1} of "
              f"{chunk['total_chunks']} in Chapter {chapter_idx} (\"{ch_title}\").\n"
              "Analyze the text above.\n"
              "Quote any key concepts, arguments, data, or technical steps you find — "
              "do NOT replace them with vague summaries.\n"
              f"Then ask: \"This chapter continues — shall I read the next part?\"\n"
              f"If yes, run: book read {bid} --mode chapter "
              f"--chapter {chapter_idx} --chunk {next_chunk}")
    else:
        next_ch = chapter_idx + 1
        has_next = next_ch < len(chapters)
        print(f"INSTRUCTION_FOR_CLAUDE: You are reading Chapter {chapter_idx} "
              f"(\"{ch_title}\") of \"{title}\".\n"
              "(1) Summarize the main ideas in 2-4 paragraphs;\n"
              "(2) Highlight the most important concept, argument, or technical detail;\n"
              "(3) If this chapter contains data, statistics, code, formulas, or "
              "step-by-step instructions — quote them explicitly; "
              "never replace with vague summaries;\n"
              "(4) Connect to previous chapters if applicable.\n"
              "Then ask ONE focused question to check understanding, and wait for response.\n"
              "After the user responds, offer to add a note "
              f"(`book note {bid} \"<insight>\" --chapter {chapter_idx} --type insight`)")
        if has_next:
            next_title = chapters[next_ch].get("title") or f"Chapter {next_ch}"
            print(f"When the user is ready, offer: \"Ready for Chapter {next_ch}: {next_title}?\"")
        else:
            print("This is the final chapter. After discussion, suggest: "
                  f"`book status {bid} finished`")


# ──────────────────────────────────────────────────────────────────────────────
# explain
# ──────────────────────────────────────────────────────────────────────────────

def cmd_explain(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    fp = _require_file(book)
    fmt = book.get("file_format") or rdr.detect_format(fp)
    query = " ".join(args.query)

    matches = rdr.search_text(fp, fmt, query)

    if not matches:
        print(f"No matches found for '{query}'.")
        print("INSTRUCTION_FOR_CLAUDE: No exact or fuzzy match was found. "
              "Tell the user and suggest trying a shorter or differently worded fragment.")
        return

    print(f"## EXPLAIN — '{query}' in {book.get('title') or bid}")
    print(f"Found {len(matches)} match(es).")
    print()
    for i, m in enumerate(matches[:5]):
        print(f"--- MATCH {i+1} (line {m['line_number']}, score {m['score']}) ---")
        print(m["context"])
        print()

    print(f"INSTRUCTION_FOR_CLAUDE: The user wants to understand '{query}' "
          f"from \"{book.get('title') or bid}\".\n"
          "Each match above shows the phrase in context.\n"
          "Explain what this means in plain language, using the surrounding text.\n"
          "If there are multiple matches, address each one.\n"
          "After explaining, ask if the user wants to add a note or continue reading.")


# ──────────────────────────────────────────────────────────────────────────────
# note
# ──────────────────────────────────────────────────────────────────────────────

def cmd_note(args):
    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    content = " ".join(args.content)
    note = lib.add_note(bid, content, chapter_idx=args.chapter, note_type=args.type)
    all_notes = lib.list_notes(bid)
    ch_label = f" (Chapter {args.chapter})" if args.chapter is not None else ""
    print(f"Note saved{ch_label} for '{book.get('title') or bid}'. "
          f"You now have {len(all_notes)} note(s) for this book.")


# ──────────────────────────────────────────────────────────────────────────────
# notes
# ──────────────────────────────────────────────────────────────────────────────

def cmd_notes(args):
    if args.search:
        query = " ".join(args.search)
        results = lib.search_notes(query)
        if not results:
            print(f"No notes found matching '{query}'.")
            return
        _sep()
        for n in results:
            book_title = n.get("book_title") or n["book_id"]
            ch_label = f" Ch.{n['chapter_idx']}" if n.get("chapter_idx") is not None else ""
            print(f"[{n['id']}] {book_title}{ch_label} ({n['note_type']}) {n['created_at'][:16]}")
            print(f"  {n['content'][:120]}")
        _sep()
        return

    if not args.id:
        print("Provide a book ID or use --search to search across all books.")
        return

    bid = _resolve_id(args.id)
    book = lib.get_book(bid)
    if not book:
        print(f"Book not found: {bid}")
        sys.exit(1)

    notes = lib.list_notes(bid, chapter_idx=args.chapter)
    if not notes:
        ch_label = f" for Chapter {args.chapter}" if args.chapter is not None else ""
        print(f"No notes{ch_label} for '{book.get('title') or bid}'.")
        return

    _sep()
    print(f"Notes for: {book.get('title') or bid}")
    if args.chapter is not None:
        print(f"Chapter: {args.chapter}")
    _sep()
    for n in notes:
        ch_label = f" [Ch.{n['chapter_idx']}]" if n.get("chapter_idx") is not None else ""
        print(f"#{n['id']}{ch_label} [{n['note_type']}] {n['created_at'][:16]}")
        print(f"  {n['content']}")
        print()


# ──────────────────────────────────────────────────────────────────────────────
# note-delete
# ──────────────────────────────────────────────────────────────────────────────

def cmd_note_delete(args):
    ans = input(f"Delete note #{args.note_id}? [y/N] ").strip().lower()
    if ans != "y":
        print("Cancelled.")
        return
    if lib.delete_note(args.note_id):
        print(f"Note #{args.note_id} deleted.")
    else:
        print(f"Note #{args.note_id} not found.")


# ──────────────────────────────────────────────────────────────────────────────
# export
# ──────────────────────────────────────────────────────────────────────────────

def cmd_export(args):
    bid = _resolve_id(args.id)
    md = lib.export_notes_markdown(bid)
    if args.output:
        out = Path(args.output).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"Exported to {out}")
    else:
        print(md)


# ──────────────────────────────────────────────────────────────────────────────
# config
# ──────────────────────────────────────────────────────────────────────────────

def cmd_config(args):
    if args.set_lib_dir:
        lib.set_lib_dir(args.set_lib_dir)
        print(f"Library directory set to: {lib.get_lib_dir()}")
    else:
        print(f"Library directory: {lib.get_lib_dir()}")
        print(f"Database: {lib.get_db_path()}")
        print(f"Files: {lib.get_files_dir()}")


# ──────────────────────────────────────────────────────────────────────────────
# Argument parser
# ──────────────────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="book",
        description="zbook — book reading assistant for Claude Code",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # add
    p = sub.add_parser("add", help="Import book file(s)")
    p.add_argument("paths", nargs="+", metavar="path", help="Path(s) to book file")
    p.add_argument("--tags", default="", help="Comma-separated tags")
    p.add_argument("--no-lookup", dest="lookup", action="store_false",
                   help="Skip Open Library metadata enrichment")

    # list
    p = sub.add_parser("list", help="List books in library")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--all", action="store_true", help="Show all books (ignore --limit)")
    p.add_argument("--status", choices=["unread", "reading", "finished"])

    # search
    p = sub.add_parser("search", help="Search library")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=10)

    # show
    p = sub.add_parser("show", help="Show book details")
    p.add_argument("id")

    # delete
    p = sub.add_parser("delete", help="Remove book from library")
    p.add_argument("id")

    # edit
    p = sub.add_parser("edit", help="Edit book metadata (key=value ...)")
    p.add_argument("id")
    p.add_argument("assignments", nargs="*", metavar="field=value")

    # tag
    p = sub.add_parser("tag", help="Add tags to a book")
    p.add_argument("id")
    p.add_argument("tags", help="Comma-separated tags to add")

    # status
    p = sub.add_parser("status", help="Set read status")
    p.add_argument("id")
    p.add_argument("status", choices=["unread", "reading", "finished"])

    # progress
    p = sub.add_parser("progress", help="Show reading progress")
    p.add_argument("id")

    # toc
    p = sub.add_parser("toc", help="Show table of contents")
    p.add_argument("id")

    # read
    p = sub.add_parser("read", help="Read a book (summary or chapter mode)")
    p.add_argument("id")
    p.add_argument("--mode", choices=["summary", "chapter"], default="summary")
    p.add_argument("--chapter", type=int, default=None, help="Chapter index (0-based)")
    p.add_argument("--chunk", type=int, default=0, help="Chunk index within chapter")

    # explain
    p = sub.add_parser("explain", help="Look up a term or phrase in the book")
    p.add_argument("id")
    p.add_argument("query", nargs="+")
    p.add_argument("--chapter", type=int, default=None)

    # note
    p = sub.add_parser("note", help="Add a note to a book")
    p.add_argument("id")
    p.add_argument("content", nargs="+")
    p.add_argument("--chapter", type=int, default=None)
    p.add_argument("--type", dest="type", default="manual",
                   choices=["manual", "summary", "insight"])

    # notes
    p = sub.add_parser("notes", help="View notes for a book")
    p.add_argument("id", nargs="?", default=None)
    p.add_argument("--search", nargs="+", metavar="keyword")
    p.add_argument("--chapter", type=int, default=None)

    # note-delete
    p = sub.add_parser("note-delete", help="Delete a note by ID")
    p.add_argument("note_id", type=int)

    # export
    p = sub.add_parser("export", help="Export notes as Markdown")
    p.add_argument("id")
    p.add_argument("--output", "-o", default=None)

    # config
    p = sub.add_parser("config", help="Show or change library settings")
    p.add_argument("--set-lib-dir", metavar="PATH")

    return parser


DISPATCH = {
    "add": cmd_add,
    "list": cmd_list,
    "search": cmd_search,
    "show": cmd_show,
    "delete": cmd_delete,
    "edit": cmd_edit,
    "tag": cmd_tag,
    "status": cmd_status,
    "progress": cmd_progress,
    "toc": cmd_toc,
    "read": cmd_read,
    "explain": cmd_explain,
    "note": cmd_note,
    "notes": cmd_notes,
    "note-delete": cmd_note_delete,
    "export": cmd_export,
    "config": cmd_config,
}


def main():
    parser = build_parser()
    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)
    handler = DISPATCH.get(args.command)
    if not handler:
        print(f"Unknown command: {args.command}")
        sys.exit(1)
    handler(args)


if __name__ == "__main__":
    main()
