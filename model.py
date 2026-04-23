"""
model.py — NPTEL Forest Management Study Generator (OpenAI version)
Generates per-week notes + quiz HTML files using OpenAI API.

Usage:
    python model.py --week 1            # Generate specific week
    python model.py --week all          # Generate all 12 weeks
    python model.py --week 1 --force    # Force regenerate even if exists
"""

import os
import sys
import json
import re
import time
import argparse
import pdfplumber
import openai
from pathlib import Path
from dotenv import load_dotenv

sys.stdout.reconfigure(encoding="utf-8")
load_dotenv()

# ─── Config ──────────────────────────────────────────────────────────────────
BASE_DIR        = Path(__file__).parent
TRANSCRIPT_PATH = BASE_DIR / "transcripts_forests.json"
ASSIGNMENTS_DIR = BASE_DIR / "assignments"
OUTPUT_DIR      = BASE_DIR / "output"
OPENAI_MODEL    = "gpt-4.1"
FONT_STACK      = "system-ui, -apple-system, 'Segoe UI', Arial, sans-serif"

WEEK_TOPICS = {
    "week1":  "What is a Forest, Forest Classification, Value of Forests",
    "week2":  "Silviculture, Plant Growth Factors, Ecological Succession",
    "week3":  "Soil and Soil Profile, Major Soil Types, Nutrient Cycles",
    "week4":  "Tree Form, Measurement of Tree Attributes",
    "week5":  "Classical Tools, Photogrammetry, LiDAR",
    "week6":  "Kinds of Threats, Forest Fire, Forest Law",
    "week7":  "Regeneration, Silvicultural Systems, Clear Felling System",
    "week8":  "Shelterwood System, Selection System, Irregular Shelterwood",
    "week9":  "Logging and Processing, Growing Stock, Yield and Sustained Yield",
    "week10": "Seed Collection, Nursery Techniques, Planting and Tending",
    "week11": "NTFP, Social Forestry, Conservation of Wild Animals",
    "week12": "Revision and Summary",
}


# ─── API Key Validation ───────────────────────────────────────────────────────
def validate_api_key(api_key: str) -> tuple[bool, str]:
    if not api_key or not api_key.strip():
        return False, "API key is empty."
    try:
        client = openai.OpenAI(api_key=api_key)
        response = client.chat.completions.create(
            model=OPENAI_MODEL,
            messages=[{"role": "user", "content": "Reply with exactly one word: OK"}],
            max_tokens=5,
        )
        reply = response.choices[0].message.content.strip()
        if reply:
            return True, f"API key is valid (model: {OPENAI_MODEL}, response: '{reply}')"
        return False, "API key returned an empty response."
    except openai.AuthenticationError:
        return False, "Invalid API key — authentication failed."
    except openai.RateLimitError:
        return False, "API key is valid but quota/rate limit is exceeded."
    except openai.PermissionDeniedError:
        return False, "API key is valid but lacks permission to use this model."
    except Exception as e:
        return False, f"Validation failed — {e}"


# ─── OpenAI Call with Retry ───────────────────────────────────────────────────
def openai_call(client: openai.OpenAI, system: str, user: str,
                max_tokens: int = 8192, max_retries: int = 5) -> str:
    for attempt in range(max_retries):
        try:
            response = client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user",   "content": user},
                ],
                max_tokens=max_tokens,
                temperature=0.4,
            )
            return response.choices[0].message.content.strip()
        except openai.RateLimitError as e:
            err   = str(e)
            match = re.search(r"try again in (\d+(?:\.\d+)?)s", err, re.IGNORECASE)
            wait  = float(match.group(1)) + 3 if match else 60
            print(f"    ⏳  Rate limit hit. Waiting {wait:.0f}s (attempt {attempt+1}/{max_retries})...")
            time.sleep(wait)
        except openai.APIError as e:
            print(f"    ⚠   API error: {e} — retrying in 10s...")
            time.sleep(10)
    raise RuntimeError(f"OpenAI call failed after {max_retries} retries.")


# ─── Skip Check ──────────────────────────────────────────────────────────────
def already_generated(week_key: str) -> bool:
    return (
        (OUTPUT_DIR / f"{week_key}_notes.html").exists() and
        (OUTPUT_DIR / f"{week_key}_quiz.html").exists()
    )


# ─── Transcript Loading ───────────────────────────────────────────────────────
def load_transcripts() -> dict:
    if not TRANSCRIPT_PATH.exists():
        raise FileNotFoundError(f"Transcripts not found at: {TRANSCRIPT_PATH}")
    with open(TRANSCRIPT_PATH, encoding="utf-8") as f:
        return json.load(f)


def get_week_content(data: dict, week_key: str) -> str:
    lectures = data.get(week_key, [])
    if not lectures:
        raise ValueError(f"No lectures found for {week_key}")
    parts = [f"=== {lec['title']} ===\n{lec['transcript']}" for lec in lectures]
    return "\n\n".join(parts)


# ─── PDF Parsing ─────────────────────────────────────────────────────────────
def extract_pdf_text(pdf_path: Path) -> str:
    """Extract raw text from all pages of a PDF."""
    with pdfplumber.open(pdf_path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return "\n".join(pages).strip()


def parse_mcqs_from_text(raw_text: str) -> list[dict]:
    """
    Regex parser: extracts questions and options from NPTEL raw text.
    NPTEL format: '1 3 Question text?' then 'a. option' lines.
    Does NOT detect correct answer (bold is lost in plain text extraction).
    """
    questions = []
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]

    i = 0
    while i < len(lines):
        q_match = re.match(r"^\d+\s+\d+\s+(.+)", lines[i])
        if q_match:
            q_text  = q_match.group(1).strip()
            options = []
            j = i + 1
            while j < len(lines):
                opt_match = re.match(r"^([a-dA-D])[.)]\s+(.+)", lines[j])
                if opt_match:
                    options.append({
                        "letter": opt_match.group(1).lower(),
                        "text":   opt_match.group(2).strip(),
                    })
                    j += 1
                elif options:
                    break
                else:
                    j += 1
            if options:
                questions.append({"question": q_text, "options": options})
            i = j
        else:
            i += 1
    return questions


def identify_correct_answers(questions: list[dict], raw_text: str, client: openai.OpenAI) -> list[dict]:
    """
    Sends the raw PDF text + parsed questions to GPT.
    GPT reads 'The correct answer is in bold' context and identifies
    the correct option for each question based on the PDF content.
    Returns questions with 'correct' field filled in.
    """
    if not questions:
        return []

    # Format questions for GPT
    q_block = ""
    for i, q in enumerate(questions, 1):
        opts = "\n".join(f"  {o['letter']}. {o['text']}" for o in q["options"])
        q_block += f"Q{i}. {q['question']}\n{opts}\n\n"

    system = (
        "You are a precise answer key extractor. "
        "You are given the raw text of an NPTEL assignment PDF and a list of parsed questions. "
        "The PDF states 'The correct answer is in bold' — your job is to identify the correct "
        "answer for each question using your knowledge of forest management and the context in the PDF. "
        "Return ONLY a valid JSON array of objects with 'q' (1-indexed question number) and 'correct' (letter a/b/c/d). "
        "No markdown. No explanation."
    )

    user = f"""PDF RAW TEXT:
{raw_text}

PARSED QUESTIONS:
{q_block}

Return a JSON array identifying the correct answer for each question.
Example: [{{"q": 1, "correct": "d"}}, {{"q": 2, "correct": "a"}}]"""

    response = client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        max_tokens=512,
        temperature=0,   # deterministic — this is factual lookup
    )
    raw = response.choices[0].message.content.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.MULTILINE)
    raw = re.sub(r"\s*```\s*$",       "", raw, flags=re.MULTILINE)

    try:
        answers = json.loads(raw.strip())
        # Map q-number → correct letter
        answer_map = {item["q"]: item["correct"].lower() for item in answers}
        for i, q in enumerate(questions, 1):
            q["correct"] = answer_map.get(i, q["options"][0]["letter"])
            q["source"]  = "assignment"
        return questions
    except (json.JSONDecodeError, KeyError) as e:
        print(f"    ⚠  Could not parse GPT answer key: {e} — marking first option as correct")
        for q in questions:
            q["correct"]      = q["options"][0]["letter"]
            q["source"]       = "assignment"
            q["needs_review"] = True
        return questions


def parse_assignment_pdf(week_num: int, client: openai.OpenAI = None) -> list[dict]:
    """
    Parses NPTEL assignment PDF:
      Step 1 — Extract raw text with pdfplumber (reliable, no font issues)
      Step 2 — Regex parse questions + options from raw text
      Step 3 — Ask GPT to identify the correct answer for each question
    """
    pdf_path = ASSIGNMENTS_DIR / f"week{week_num}.pdf"
    if not pdf_path.exists():
        print(f"    ⚠  No PDF found at {pdf_path} — skipping assignment questions")
        return []

    # Step 1: Extract text
    raw_text = extract_pdf_text(pdf_path)
    if not raw_text:
        print(f"    ⚠  PDF text extraction returned empty — skipping")
        return []
    print(f"    ✓  Extracted {len(raw_text)} chars from PDF")

    # Step 2: Regex parse questions
    questions = parse_mcqs_from_text(raw_text)
    if not questions:
        print(f"    ⚠  Regex parser found 0 questions in extracted text")
        return []
    print(f"    ✓  Regex parsed {len(questions)} question(s)")

    # Step 3: GPT identifies correct answers
    if client:
        print(f"    ✓  Asking GPT to identify correct answers...")
        questions = identify_correct_answers(questions, raw_text, client)
        print(f"    ✓  Correct answers identified")
    else:
        # No client passed — mark all as needs_review
        for q in questions:
            q["correct"]      = q["options"][0]["letter"]
            q["source"]       = "assignment"
            q["needs_review"] = True

    return questions


# ─── OpenAI: Detailed Notes ───────────────────────────────────────────────────
def generate_notes_html(week_key: str, content: str, client: openai.OpenAI) -> str:
    week_num = week_key.replace("week", "")
    topics   = WEEK_TOPICS.get(week_key, "")

    system = (
        "You are a senior forest science professor and expert NPTEL educator. "
        "You write thorough, textbook-quality study notes that leave no concept unexplained. "
        "Your notes are comprehensive enough that a student needs no other resource to pass the exam."
    )

    user = f"""COURSE: Forests and Their Management (NPTEL)
WEEK {week_num} — Topics: {topics}

Transform the full lecture transcripts below into COMPREHENSIVE, DETAILED study notes.

CONTENT REQUIREMENTS — be exhaustive on every point:

1. OVERVIEW PARAGRAPH (3-5 sentences covering what this week teaches and why it matters)

2. ONE <section> PER LECTURE containing ALL of the following:
   a) <h2> with the exact lecture title
   b) Detailed introduction paragraph explaining the topic's significance (4-6 sentences)
   c) EVERY concept from the transcript — leave nothing out:
      - Every definition, term, classification, formula, or fact mentioned
      - Every example, case study, or illustration given by the lecturer
      - Every comparison or contrast made
      - Every numerical value, threshold, or measurement mentioned
      - Every law, court ruling, or official definition cited
   d) <h3> for every sub-topic within a lecture
   e) <ul> bullet lists for classifications, types, characteristics, steps
   f) <table> for any comparisons (forest types, soil types, values, etc.)
      Format: <table><thead><tr><th>...</th></tr></thead><tbody>...</tbody></table>
   g) <div class="definition-box"><strong>Term:</strong> definition</div> for every formal definition
   h) <div class="example-box"><strong>Example:</strong> details</div> for examples and case studies
   i) <div class="note-box"><strong>Note:</strong> caveat</div> for important exceptions

3. EXAM KEY POINTS at the very end:
   <section class="key-points">
     <h2>Key Points to Remember for Exam</h2>
     <ul>20-25 specific, precise exam facts including numbers, names, legal definitions, classifications</ul>
   </section>

HTML RULES:
- Return ONLY inner HTML (NO <html><head><body> tags)
- Every concept from the transcript must appear in the notes
- Minimum 1500 words of content
- Use: <section>, <h2>, <h3>, <p>, <ul>, <ol>, <li>, <strong>, <table>, <thead>, <tbody>, <tr>, <th>, <td>, <div>

LECTURE TRANSCRIPTS (use ALL content — do not skip anything):
{content}"""

    return openai_call(client, system, user, max_tokens=8192)


# ─── OpenAI: Example Questions ───────────────────────────────────────────────
def generate_example_questions(
    week_key: str, content: str, original_questions: list[dict], client: openai.OpenAI
) -> list[dict]:
    week_num = week_key.replace("week", "")
    topics   = WEEK_TOPICS.get(week_key, "")

    if original_questions:
        orig_block = ""
        for i, q in enumerate(original_questions, 1):
            opts = "\n".join(f"  {o['letter']}. {o['text']}" for o in q["options"])
            orig_block += f"Q{i}. {q['question']}\n{opts}\nCorrect: {q['correct'].upper()}\n\n"
    else:
        orig_block = "(No assignment questions provided for this week)"

    system = "You are an expert NPTEL exam question setter. Return only a valid JSON array, no other text."

    user = f"""COURSE: Forests and Their Management (NPTEL) — Week {week_num}
Topics: {topics}

STEP 1 — STUDY THE ORIGINAL QUESTIONS (learn the style, do not repeat topics):
{orig_block}

STEP 2 — LECTURE CONTENT:
{content[:10000]}

STEP 3 — GENERATE 12 NEW PRACTICE QUESTIONS:
- Match the exact style and difficulty of the originals
- Cover topics NOT already tested above
- 4 options per question (a, b, c, d), exactly one correct
- Mix: definitions, "which is NOT", "according to...", classification questions
- No duplicate or paraphrase of original questions

Return ONLY a valid JSON array. No markdown. No backticks.
[
  {{
    "question": "...",
    "options": [
      {{"letter": "a", "text": "..."}},
      {{"letter": "b", "text": "..."}},
      {{"letter": "c", "text": "..."}},
      {{"letter": "d", "text": "..."}}
    ],
    "correct": "b"
  }}
]"""

    raw = openai_call(client, system, user, max_tokens=4096)
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.MULTILINE)
    raw = re.sub(r"\s*```\s*$",       "", raw, flags=re.MULTILINE)
    raw = raw.strip()

    try:
        questions = json.loads(raw)
        for q in questions:
            q["source"] = "generated"
        return questions
    except json.JSONDecodeError as e:
        print(f"    ⚠  Could not parse generated questions: {e}")
        print(f"       Preview: {raw[:300]}")
        return []


# ─── HTML: Notes Page ─────────────────────────────────────────────────────────
def build_notes_html(week_key: str, notes_content: str) -> str:
    week_num = week_key.replace("week", "")
    topics   = WEEK_TOPICS.get(week_key, "")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Week {week_num} Notes — Forest Management</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: {FONT_STACK};
      background: #f7f8fa;
      color: #1a1a1a;
      line-height: 1.75;
      font-size: 16px;
    }}
    .page {{ max-width: 860px; margin: 0 auto; padding: 48px 28px 120px; }}

    .week-badge {{
      display: inline-block; background: #166534; color: #fff;
      font-size: 11px; font-weight: 700; letter-spacing: 1.5px;
      text-transform: uppercase; padding: 4px 14px; border-radius: 20px; margin-bottom: 16px;
    }}
    h1 {{ font-size: 32px; font-weight: 800; color: #111; line-height: 1.2; margin-bottom: 8px; }}
    .subtitle {{
      font-size: 16px; color: #6b7280; margin-bottom: 40px;
      padding-bottom: 32px; border-bottom: 2px solid #e5e7eb;
    }}

    h2 {{
      font-size: 22px; font-weight: 700; color: #111;
      margin: 48px 0 14px; padding-bottom: 8px; border-bottom: 2px solid #d1fae5;
    }}
    h3 {{ font-size: 17px; font-weight: 700; color: #166534; margin: 26px 0 10px; }}

    p  {{ font-size: 15px; color: #374151; margin: 11px 0; }}
    ul, ol {{ margin: 11px 0 11px 24px; }}
    li {{ font-size: 15px; color: #374151; margin-bottom: 7px; line-height: 1.65; }}
    strong {{ font-weight: 700; color: #111; }}

    table {{ width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 14px; }}
    th {{ background: #166534; color: #fff; padding: 10px 14px; text-align: left; font-weight: 600; }}
    td {{ padding: 9px 14px; border-bottom: 1px solid #e5e7eb; color: #374151; }}
    tr:nth-child(even) td {{ background: #f9fafb; }}

    .definition-box {{
      background: #eff6ff; border-left: 4px solid #3b82f6;
      border-radius: 0 8px 8px 0; padding: 14px 18px; margin: 14px 0;
      font-size: 15px; color: #1e40af;
    }}
    .example-box {{
      background: #fefce8; border-left: 4px solid #eab308;
      border-radius: 0 8px 8px 0; padding: 14px 18px; margin: 14px 0;
      font-size: 15px; color: #713f12;
    }}
    .note-box {{
      background: #fff7ed; border-left: 4px solid #f97316;
      border-radius: 0 8px 8px 0; padding: 14px 18px; margin: 14px 0;
      font-size: 15px; color: #9a3412;
    }}

    section.key-points {{
      background: #f0fdf4; border: 2px solid #166534;
      border-radius: 12px; padding: 28px 32px; margin: 52px 0 0;
    }}
    section.key-points h2 {{
      color: #14532d; font-size: 18px; margin-top: 0;
      padding-bottom: 10px; border-bottom: 2px solid #bbf7d0;
    }}
    section.key-points li {{ color: #166534; font-size: 15px; font-weight: 500; }}
  </style>
</head>
<body>
  <div class="page">
    <span class="week-badge">Week {week_num}</span>
    <h1>Forests and Their Management</h1>
    <p class="subtitle">NPTEL Study Notes &nbsp;·&nbsp; {topics}</p>
    {notes_content}
  </div>
</body>
</html>"""


# ─── HTML: Quiz Page ──────────────────────────────────────────────────────────
def build_quiz_html(
    week_key: str,
    assignment_questions: list[dict],
    generated_questions: list[dict],
) -> str:
    week_num   = week_key.replace("week", "")
    topics     = WEEK_TOPICS.get(week_key, "")
    answer_key = {}
    cards_html = ""

    def make_cards(questions: list[dict], prefix: str) -> str:
        html = ""
        for i, q in enumerate(questions, 1):
            qid          = f"{prefix}_{i}"
            correct      = q.get("correct", q["options"][0]["letter"])
            needs_review = q.get("needs_review", False)
            answer_key[qid] = correct

            options_html = ""
            for opt in q["options"]:
                options_html += f"""
            <div class="option" id="{qid}_{opt['letter']}">
              <span class="opt-letter">{opt['letter'].upper()}</span>
              <span class="opt-text">{opt['text']}</span>
            </div>"""

            correct_text = next((o["text"] for o in q["options"] if o["letter"] == correct), "")
            review_tag   = '<span class="review-tag">⚠ Answer needs verification</span>' if needs_review else ""

            html += f"""
        <div class="q-card">
          <div class="q-num">Question {i} {review_tag}</div>
          <div class="q-text">{q['question']}</div>
          <div class="options">{options_html}
          </div>
          <div class="answer-box" id="ans_{qid}">
            Correct Answer: <strong>{correct.upper()}. {correct_text}</strong>
          </div>
        </div>"""
        return html

    if assignment_questions:
        cards_html += """
      <div class="section-label">
        <span class="badge badge-assignment">📋 Original Assignment Questions</span>
        <p class="badge-note">From the official NPTEL weekly assignment</p>
      </div>"""
        cards_html += make_cards(assignment_questions, "a")
    else:
        cards_html += """
      <div class="empty-note">
        ⚠ No assignment PDF found for this week. Place week{week_num}.pdf in the assignments/ folder and run with --force.
      </div>"""

    if generated_questions:
        cards_html += """
      <div class="section-label" style="margin-top:48px;">
        <span class="badge badge-generated">🤖 AI Practice Questions</span>
        <p class="badge-note">Generated from lecture content — covers topics not in the assignment</p>
      </div>"""
        cards_html += make_cards(generated_questions, "g")

    answer_key_js = json.dumps(answer_key)
    total = len(assignment_questions) + len(generated_questions)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Week {week_num} Quiz — Forest Management</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: {FONT_STACK}; background: #f7f8fa; color: #1a1a1a; }}

    .top-bar {{
      background: #fff; border-bottom: 1px solid #e5e7eb; padding: 14px 24px;
      position: sticky; top: 0; z-index: 100;
      display: flex; justify-content: space-between; align-items: center; gap: 16px;
    }}
    .top-bar-left h1 {{ font-size: 17px; font-weight: 700; color: #111; }}
    .top-bar-left p  {{ font-size: 12px; color: #9ca3af; margin-top: 2px; }}
    .stats {{ display: flex; gap: 24px; }}
    .stat {{ text-align: center; }}
    .stat-num   {{ font-size: 20px; font-weight: 800; color: #166534; }}
    .stat-label {{ font-size: 10px; color: #9ca3af; text-transform: uppercase; letter-spacing: 0.5px; }}
    .show-btn {{
      background: #166534; color: #fff; border: none;
      padding: 9px 20px; border-radius: 8px; font-size: 14px; font-weight: 700;
      cursor: pointer; white-space: nowrap; transition: background 0.2s;
      font-family: {FONT_STACK};
    }}
    .show-btn:hover  {{ background: #14532d; }}
    .show-btn.active {{ background: #b91c1c; }}

    .page {{ max-width: 820px; margin: 0 auto; padding: 28px 20px 100px; }}

    .section-label {{ margin-bottom: 14px; }}
    .badge {{ display: inline-block; font-size: 13px; font-weight: 700; padding: 6px 16px; border-radius: 20px; }}
    .badge-assignment {{ background: #dbeafe; color: #1d4ed8; border: 1px solid #93c5fd; }}
    .badge-generated  {{ background: #f3e8ff; color: #7c3aed; border: 1px solid #c4b5fd; }}
    .badge-note {{ font-size: 12px; color: #9ca3af; margin-top: 5px; }}
    .empty-note {{
      background: #fff7ed; border: 1px solid #fed7aa; border-radius: 10px;
      padding: 16px 20px; font-size: 14px; color: #9a3412; margin-bottom: 24px;
    }}

    .q-card {{
      background: #fff; border: 1px solid #e5e7eb; border-radius: 12px;
      padding: 22px 24px; margin-bottom: 12px; transition: box-shadow 0.2s;
    }}
    .q-card:hover {{ box-shadow: 0 4px 16px rgba(0,0,0,0.07); }}
    .q-num {{
      font-size: 11px; font-weight: 700; text-transform: uppercase;
      letter-spacing: 1px; color: #d1d5db; margin-bottom: 8px;
      display: flex; align-items: center; gap: 10px;
    }}
    .review-tag {{
      font-size: 10px; font-weight: 600; color: #b45309;
      background: #fef3c7; padding: 2px 8px; border-radius: 10px;
      text-transform: none; letter-spacing: 0;
    }}
    .q-text {{ font-size: 16px; font-weight: 600; color: #111; line-height: 1.5; margin-bottom: 16px; }}
    .options {{ display: flex; flex-direction: column; gap: 8px; }}
    .option {{
      display: flex; align-items: center; gap: 12px;
      padding: 10px 14px; border: 1.5px solid #e5e7eb;
      border-radius: 8px; transition: all 0.15s;
    }}
    .opt-letter {{
      width: 30px; height: 30px; background: #f3f4f6; border-radius: 50%;
      display: flex; align-items: center; justify-content: center;
      font-size: 12px; font-weight: 700; color: #6b7280; flex-shrink: 0;
    }}
    .opt-text {{ font-size: 15px; color: #374151; line-height: 1.4; }}
    .option.correct {{ background: #f0fdf4; border-color: #22c55e; }}
    .option.correct .opt-letter {{ background: #16a34a; color: #fff; }}
    .option.correct .opt-text {{ color: #14532d; font-weight: 600; }}
    .answer-box {{
      display: none; margin-top: 12px; padding: 10px 16px;
      background: #f0fdf4; border: 1px solid #bbf7d0;
      border-radius: 8px; font-size: 14px; color: #166534;
    }}
  </style>
</head>
<body>
  <div class="top-bar">
    <div class="top-bar-left">
      <h1>Week {week_num} &mdash; Practice Quiz</h1>
      <p>Forests and Their Management &nbsp;·&nbsp; NPTEL &nbsp;·&nbsp; {topics}</p>
    </div>
    <div class="stats">
      <div class="stat"><div class="stat-num">{len(assignment_questions)}</div><div class="stat-label">Assignment</div></div>
      <div class="stat"><div class="stat-num">{len(generated_questions)}</div><div class="stat-label">Practice</div></div>
      <div class="stat"><div class="stat-num">{total}</div><div class="stat-label">Total</div></div>
    </div>
    <button class="show-btn" id="toggleBtn" onclick="toggleAnswers()">Show Answers</button>
  </div>

  <div class="page">
    {cards_html}
  </div>

  <script>
    const KEY = {answer_key_js};
    let visible = false;
    function toggleAnswers() {{
      visible = !visible;
      const btn = document.getElementById('toggleBtn');
      btn.textContent = visible ? 'Hide Answers' : 'Show Answers';
      btn.className   = visible ? 'show-btn active' : 'show-btn';
      for (const [qid, correct] of Object.entries(KEY)) {{
        const box = document.getElementById('ans_' + qid);
        if (box) box.style.display = visible ? 'block' : 'none';
        const opt = document.getElementById(qid + '_' + correct);
        if (opt) opt.className = visible ? 'option correct' : 'option';
      }}
    }}
  </script>
</body>
</html>"""


# ─── Core: Process One Week ───────────────────────────────────────────────────
def process_week(week_key: str, data: dict, client: openai.OpenAI, force: bool = False) -> str:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    notes_path = OUTPUT_DIR / f"{week_key}_notes.html"
    quiz_path  = OUTPUT_DIR / f"{week_key}_quiz.html"

    if not force and notes_path.exists() and quiz_path.exists():
        print(f"  ⏭  {week_key}: already generated — skipping  (use --force to regenerate)")
        return "skipped"

    print(f"\n📖  Processing {week_key}  [{WEEK_TOPICS.get(week_key, '')}]")

    try:
        content = get_week_content(data, week_key)

        print("  → Generating detailed lecture notes...")
        notes_inner = generate_notes_html(week_key, content, client)
        notes_path.write_text(build_notes_html(week_key, notes_inner), encoding="utf-8")
        print(f"  ✅  Notes saved → {notes_path}")

        week_num = int(week_key.replace("week", ""))
        print(f"  → Parsing assignment PDF (week{week_num}.pdf)...")
        assignment_qs = parse_assignment_pdf(week_num, client)
        print(f"  ✅  Found {len(assignment_qs)} assignment question(s)")

        print("  → Generating 12 AI practice questions...")
        generated_qs = generate_example_questions(week_key, content, assignment_qs, client)
        print(f"  ✅  Generated {len(generated_qs)} practice question(s)")

        quiz_path.write_text(
            build_quiz_html(week_key, assignment_qs, generated_qs), encoding="utf-8"
        )
        print(f"  ✅  Quiz saved  → {quiz_path}")
        return "generated"

    except Exception as e:
        print(f"  ❌  Error on {week_key}: {e}")
        return "error"


# ─── CLI Entry Point ──────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Generate NPTEL Forest Management study material")
    parser.add_argument("--week",  type=str, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        api_key = input("🔑 Enter your OpenAI API key: ").strip()

    print("\n🔑  Validating API key...")
    valid, message = validate_api_key(api_key)
    if not valid:
        print(f"❌  {message}")
        sys.exit(1)
    print(f"✅  {message}\n")

    client    = openai.OpenAI(api_key=api_key)
    data      = load_transcripts()
    all_weeks = list(data.keys())

    if args.week is None:
        week_input = input("Enter week(s) to process (1-12, comma-separated, or 'all'): ").strip()
    else:
        week_input = args.week

    if week_input.lower() == "all":
        selected = all_weeks
    else:
        nums     = [w.strip() for w in week_input.replace(" ", "").split(",")]
        selected = [f"week{n}" for n in nums if f"week{n}" in data]
        if not selected:
            print(f"❌  No valid weeks found in input: {week_input}")
            sys.exit(1)

    print(f"📚  Weeks to process: {', '.join(selected)}")
    if args.force:
        print("⚠   --force flag set: will regenerate existing files\n")

    results = {"generated": 0, "skipped": 0, "error": 0}
    for wk in selected:
        status = process_week(wk, data, client, force=args.force)
        results[status] += 1

    print(f"\n{'─' * 50}")
    print(f"🎉  Done!  Generated: {results['generated']}  |  Skipped: {results['skipped']}  |  Errors: {results['error']}")
    if results["generated"] > 0:
        print(f"📂  Output: {OUTPUT_DIR.resolve()}")
        print(f"🚀  Run:    streamlit run app.py")


if __name__ == "__main__":
    main()