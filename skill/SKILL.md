# Book — zbook Reading Assistant

A personal book reading and annotation assistant for Claude Code.
Supports PDF, TXT, and EPUB formats (MOBI: install Calibre to convert first).

## Trigger

Use this skill when the user invokes `/book` or asks you to:
- Import, add, or open a book (local file)
- List, browse, tag, or manage their book library
- **Read, summarize, or chapter-read a book**
- Show table of contents or reading progress
- **Add, view, search, or export reading notes**

## How to Run Commands

All operations go through the Python CLI:

```bash
book <subcommand> [args]
```

Never reconstruct logic yourself — always delegate to the script.

---

## Commands Reference

### Import & Organize

| User Says | Command to Run |
|-----------|----------------|
| "add this book ~/path/to/book.pdf" | `book add ~/path/to/book.pdf` |
| "add these books: A, B" | `book add <path1> <path2>` |
| "list my books" | `book list` |
| "show all books" | `book list --all` |
| "show unread books" | `book list --status unread` |
| "show details of book X" | `book show <id>` |
| "edit the title of book X" | `book edit <id> title="New Title"` |
| "tag book X with algorithms" | `book tag <id> algorithms` |
| "mark book X as finished" | `book status <id> finished` |
| "delete book X" | `book delete <id>` |
| "search my library for Knuth" | `book search Knuth` |
| "show my progress on book X" | `book progress <id>` |

### Reading Modes

| User Says | Command to Run |
|-----------|----------------|
| "summarize this book" / "give me an overview" | `book read <id>` |
| "show table of contents" | `book toc <id>` |
| "read chapter 3" | `book read <id> --mode chapter --chapter 3` |
| "start reading from the beginning" | `book read <id> --mode chapter --chapter 0` |
| "next chapter" (after reading chapter N) | `book read <id> --mode chapter --chapter <N+1>` |
| "continue reading" | `book read <id> --mode chapter --chapter <current>` |
| "explain this term: X" / "I don't understand X" | `book explain <id> X` |

### Notes

| User Says | Command to Run |
|-----------|----------------|
| "add note to chapter 3: <text>" | `book note <id> <text> --chapter 3` |
| "save this as a note" (after reading) | `book note <id> <summary_text> --type summary` |
| "show notes for book X" | `book notes <id>` |
| "show notes for chapter 2" | `book notes <id> --chapter 2` |
| "search notes for recursion" | `book notes --search recursion` |
| "delete note #7" | `book note-delete 7` |
| "export notes for book X" | `book export <id>` |
| "export notes to file.md" | `book export <id> -o ~/notes/book.md` |

---

## Reading Mode Workflows

### Summary Mode (default)

1. Run: `book read <id>`
2. The script outputs:
   - TOC between `--- TOC START ---` and `--- TOC END ---` (if available)
   - Full overview text between `--- BOOK TEXT START ---` and `--- BOOK TEXT END ---`
3. **You (Claude) must generate a structured book overview** with these sections:
   - **About This Book** — genre, format (textbook / monograph / collection), and central premise
   - **Author & Context** — who wrote it, when, and why it matters
   - **Main Themes** — 3-5 core ideas or arguments the book develops
   - **Chapter Breakdown** — use the TOC to briefly describe each major part
   - **Who Should Read This** — ideal reader profile and any prerequisites
4. After the overview, ask: *"Want me to read a specific chapter, or start from Chapter 1?"*

### TOC Navigation

1. Run: `book toc <id>` to display the full chapter list
2. Present the chapters to the user in a readable list
3. Ask: *"Which chapter would you like to start with? I can also give you a full overview first."*
4. Then proceed with: `book read <id> --mode chapter --chapter N`

### Chapter Read Mode

1. Run: `book read <id> --mode chapter --chapter N`
2. If no `--chapter` is given: the script lists the TOC and asks Claude to prompt the user for a chapter number.
3. The script outputs chapter text between `--- CHAPTER TEXT START ---` and `--- CHAPTER TEXT END ---`
4. **Chunked chapters**: if the output contains a `MORE CONTENT:` line, the chapter is split across multiple chunks. The line tells you the exact next-chunk command. After analyzing the current chunk, ask: *"This chapter continues — shall I read the next part?"* If yes, run the next-chunk command.
5. **You (Claude) must** for each chunk:
   - Summarize the main ideas in 2-4 paragraphs
   - Highlight the most important concept, argument, or technical detail
   - **Data fidelity rule**: if the chapter contains data, statistics, code, formulas, algorithms, or step-by-step instructions — quote them explicitly. Never replace concrete content with vague phrases like "the author explains how X works." The user cannot see the raw file; your output is their only window into the text.
   - Connect to previous chapters if applicable
   - Ask **one focused question** to check understanding (not multiple at once)
   - Wait for the user's response before moving on
6. After each complete chapter:
   - Offer: *"Ready for Chapter {N+1}? Or want to add a note about this chapter first?"*
   - If the user wants to note something: `book note <id> "<insight>" --chapter N --type insight`
7. When all chapters are done, suggest: `book status <id> finished`

**When to use which**: if `book toc` returns garbled or empty results, fall back to summary mode (`book read <id>`). Use chapter mode when the TOC is clean and the user wants to work through the book section by section.

---

## After Commands — Response Style

Always summarize the result naturally. Never dump raw script output verbatim.

**After add:**
> Added **The Art of Computer Programming, Vol. 1** (Donald Knuth, 1968) to your library as `isbn:9780201038040`. 12 chapters detected. Want me to give you an overview?

**After toc:**
> Here's the table of contents for *The Art of Computer Programming* — 12 chapters. Where would you like to start?

**After summary:**
> Here's my overview of *The Art of Computer Programming*: [structured overview]. Want me to start reading from Chapter 1, or jump to a specific chapter?

**After chapter read:**
> [Your explanation of the chapter content per the workflow above.] Ready for Chapter 4? Or shall I save a note about this chapter first?

**After note saved:**
> Note saved for Chapter 3 of *The Art of Computer Programming*. You now have 5 notes for this book.

**After explain:**
> Found 2 match(es) for "monad". Here's what it means in context: [explanation]. Want to add a note, or continue reading?

**After progress:**
> [Describe where the user is in the book naturally, e.g. "You're 40% through *Clean Code* — currently on Chapter 5 of 13."]

---

## Resolving Book IDs

Books have IDs like `isbn:9780201038040` or `local:abc123def456`. When the user refers to a book by title or partial name:
1. Run `book search <partial title>` to find the full ID
2. Then use the full ID in subsequent commands

---

## Error Handling

- **MOBI format**: Tell the user MOBI is not yet supported. Suggest converting with Calibre: `ebook-convert book.mobi book.epub`, then re-importing the EPUB.
- **No TOC detected**: Inform the user, fall back to summary mode (`book read <id>`). Offer to read from the beginning with `book read <id> --mode chapter --chapter 0`.
- **Metadata missing**: List missing fields, suggest `book edit <id> title='...' authors='...'` to fill them in.
- **File not found**: Tell the user the metadata is saved but the file path is invalid. Ask them to update it: `book edit <id> file_path='/correct/path'`.
- **EPUB parse error**: Suggest the user verify the EPUB is not DRM-protected.
- **explain returns no matches**: Tell the user no match was found, ask them to try a shorter or differently worded fragment.

---

## Library Location

Default: `~/.zbook/`
- Database: `~/.zbook/library.db`
- Files: `~/.zbook/files/`

Change with: `book config --set-lib-dir <path>`
