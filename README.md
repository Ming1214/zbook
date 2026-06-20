# zbook

A personal book reading and annotation assistant for Claude Code. Import PDF, EPUB, and TXT files into a local library, read them chapter by chapter with Claude's help, and save notes as you go.

## Features

- **Multi-format support**: PDF, EPUB, TXT (MOBI via Calibre conversion)
- **Metadata enrichment**: automatically fetches title, author, publisher, and ISBN from [Open Library](https://openlibrary.org)
- **Reading modes**: full-book summary overview or chapter-by-chapter guided reading
- **Notes system**: add, search, and export notes tied to specific chapters
- **Progress tracking**: per-book read status (`unread` / `reading` / `finished`) and current chapter position
- **Full-text search**: FTS5-powered search across your library and notes

## Installation

```bash
pip install -e .
```

Requires Python 3.9+. Dependencies: `pymupdf`, `requests`, `ebooklib`.

The library is stored at `~/.zbook/` by default (SQLite database + optional file copies).

## Quick Start

```bash
# Import a book (fetches metadata from Open Library automatically)
book add ~/Downloads/clean-code.pdf

# Get a full overview summary
book read isbn:9780132350884

# Browse the table of contents
book toc isbn:9780132350884

# Read chapter by chapter
book read isbn:9780132350884 --mode chapter --chapter 0
book read isbn:9780132350884 --mode chapter --chapter 1

# Save a note
book note isbn:9780132350884 "Functions should do one thing" --chapter 3 --type insight

# Export notes to Markdown
book export isbn:9780132350884 -o ~/notes/clean-code.md
```

## Commands

### Library Management

| Command | Description |
|---------|-------------|
| `book add <path> [<path>...]` | Import book file(s) into library |
| `book list [--status unread\|reading\|finished]` | List books |
| `book search <query>` | Full-text search across library |
| `book show <id>` | Show book details |
| `book edit <id> field=value ...` | Edit metadata fields |
| `book tag <id> <tags>` | Add comma-separated tags |
| `book status <id> unread\|reading\|finished` | Set read status |
| `book delete <id>` | Remove book from library |

### Reading

| Command | Description |
|---------|-------------|
| `book read <id>` | Generate a structured book overview (summary mode) |
| `book read <id> --mode chapter --chapter N` | Read chapter N |
| `book read <id> --mode chapter --chapter N --chunk K` | Read chunk K of a long chapter |
| `book toc <id>` | Show table of contents |
| `book progress <id>` | Show reading progress bar |
| `book explain <id> <term>` | Look up a term or phrase in the book text |

### Notes

| Command | Description |
|---------|-------------|
| `book note <id> <text> [--chapter N] [--type manual\|summary\|insight]` | Add a note |
| `book notes <id> [--chapter N]` | View notes for a book |
| `book notes --search <keyword>` | Search notes across all books |
| `book note-delete <note_id>` | Delete a note |
| `book export <id> [-o output.md]` | Export notes as Markdown |

### Configuration

```bash
book config                        # Show library path and database location
book config --set-lib-dir <path>   # Change library directory
```

## Book IDs

Books are identified by:
- `isbn:9780132350884` — when an ISBN is detected
- `local:abc123def456` — MD5 hash of the file content

Pass a partial title to most commands and zbook will resolve it automatically:

```bash
book show "clean code"   # resolves to the matching book ID
```

## Claude Code Integration

zbook ships with a Claude Code skill (`skill/SKILL.md`) that wires the `/book` slash command to this CLI. Claude handles the reading workflow — summarizing chapters, asking comprehension questions, and offering to save notes — while the `book` binary handles all file I/O and database operations.

## Notes

- **MOBI**: not natively supported. Convert first with Calibre: `ebook-convert book.mobi book.epub`
- **DRM-protected EPUBs**: will fail to parse; remove DRM before importing
- Metadata lookup requires internet access; use `--no-lookup` to skip it
