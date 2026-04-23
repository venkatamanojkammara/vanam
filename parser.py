"""
parse_debug.py — PDF Assignment Parser Debugger
Run: python parse_debug.py
Shows exactly what pdfplumber sees so you can fix the parser.
"""

import sys
import re
import pdfplumber
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR        = Path(__file__).parent
ASSIGNMENTS_DIR = BASE_DIR / "assignments"


def debug_pdf(pdf_path: Path):
    print(f"\n{'═' * 60}")
    print(f"FILE: {pdf_path}")
    print(f"{'═' * 60}")

    with pdfplumber.open(pdf_path) as pdf:
        print(f"Pages: {len(pdf.pages)}\n")

        for page_num, page in enumerate(pdf.pages, 1):
            chars = page.chars
            print(f"── Page {page_num} ── ({len(chars)} chars)")

            if not chars:
                print("  [empty page]\n")
                continue

            # ── 1. Show all unique font names found on this page ──
            fonts = sorted(set(c.get("fontname", "?") for c in chars))
            print(f"\n  Fonts on page: {fonts}")

            # ── 2. Group chars into lines by y-position ──
            lines_dict: dict[float, list] = {}
            for char in chars:
                y = round(char["top"], 0)
                lines_dict.setdefault(y, []).append(char)

            # ── 3. Print every line with bold flag and font sample ──
            print(f"\n  {'BOLD?':<6}  {'LINE TEXT'}")
            print(f"  {'─'*5}  {'─'*50}")

            line_data = []
            for y in sorted(lines_dict.keys()):
                line_chars    = sorted(lines_dict[y], key=lambda c: c["x0"])
                text          = "".join(c["text"] for c in line_chars).strip()
                if not text:
                    continue
                content_chars = [c for c in line_chars if c["text"].strip()]
                bold_count    = sum(
                    1 for c in content_chars
                    if "Bold" in c.get("fontname", "") or "bold" in c.get("fontname", "").lower()
                )
                is_bold = len(content_chars) > 0 and (bold_count / len(content_chars)) >= 0.5

                # Sample font from first char
                first_font = content_chars[0].get("fontname", "?") if content_chars else "?"

                line_data.append({"text": text, "bold": is_bold, "font": first_font})
                bold_marker = "YES" if is_bold else ""
                print(f"  {bold_marker:<6}  {text[:80]}  [{first_font}]")

            # ── 4. Try pattern matching ──
            print(f"\n  Pattern matching results:")
            print(f"  {'─' * 50}")

            q_pattern   = re.compile(r"^\d+\s+\d+\s+(.+)")
            opt_pattern = re.compile(r"^([a-dA-D])[.)]\s+(.+)")

            matched_questions = 0
            matched_options   = 0

            for line in line_data:
                if q_pattern.match(line["text"]):
                    matched_questions += 1
                    print(f"  ✅ QUESTION : {line['text'][:70]}")
                elif opt_pattern.match(line["text"]):
                    matched_options += 1
                    marker = "  [BOLD=correct]" if line["bold"] else ""
                    print(f"  ✅ OPTION   : {line['text'][:70]}{marker}")

            print(f"\n  → Matched {matched_questions} question line(s), {matched_options} option line(s)")

            # ── 5. If nothing matched, show raw lines for inspection ──
            if matched_questions == 0:
                print("\n  ⚠  No question lines matched. Raw lines (first 30):")
                for line in line_data[:30]:
                    print(f"     repr: {repr(line['text'][:80])}")

            print()

    # ── 6. Also dump raw text via extract_text() for comparison ──
    print(f"\n{'─' * 60}")
    print("RAW extract_text() output (first 2000 chars):")
    print(f"{'─' * 60}")
    with pdfplumber.open(pdf_path) as pdf:
        raw = "\n".join(p.extract_text() or "" for p in pdf.pages)
    print(raw[:2000])
    print(f"\n{'─' * 60}")
    print("repr() of first 500 chars (shows hidden characters):")
    print(f"{'─' * 60}")
    print(repr(raw[:500]))


def main():
    # Find available PDFs
    pdfs = sorted(ASSIGNMENTS_DIR.glob("week*.pdf")) if ASSIGNMENTS_DIR.exists() else []

    if not pdfs:
        print(f"❌  No PDFs found in: {ASSIGNMENTS_DIR.resolve()}")
        sys.exit(1)

    print(f"Found {len(pdfs)} PDF(s): {[p.name for p in pdfs]}")

    if len(pdfs) == 1:
        target = pdfs[0]
    else:
        print("\nWhich file to debug?")
        for i, p in enumerate(pdfs, 1):
            print(f"  {i}. {p.name}")
        choice = input("Enter number (or press Enter for week1.pdf): ").strip()
        if not choice:
            target = ASSIGNMENTS_DIR / "week1.pdf"
        else:
            target = pdfs[int(choice) - 1]

    debug_pdf(target)


if __name__ == "__main__":
    main()