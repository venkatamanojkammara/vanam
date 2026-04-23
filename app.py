import streamlit as st
import streamlit.components.v1 as components
from pathlib import Path

OUTPUT_DIR = Path(__file__).parent / "output"

WEEK_LABELS = {
    "week1":  "Week 1  —  What is a Forest?",
    "week2":  "Week 2  —  Silviculture Basics",
    "week3":  "Week 3  —  Soil & Nutrient Cycles",
    "week4":  "Week 4  —  Tree Measurement",
    "week5":  "Week 5  —  Remote Sensing Tools",
    "week6":  "Week 6  —  Forest Threats & Law",
    "week7":  "Week 7  —  Regeneration Systems",
    "week8":  "Week 8  —  Shelterwood Systems",
    "week9":  "Week 9  —  Logging & Yield",
    "week10": "Week 10 —  Nursery & Planting",
    "week11": "Week 11 —  NTFP & Conservation",
    "week12": "Week 12 —  Revision",
}

st.set_page_config(
    page_title="Forest Management — NPTEL",
    page_icon="🌳",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("🌳 Forest Management")
    st.caption("NPTEL Course Study App")
    st.divider()

    available = [
        wk for wk in WEEK_LABELS
        if (OUTPUT_DIR / f"{wk}_notes.html").exists()
        or (OUTPUT_DIR / f"{wk}_quiz.html").exists()
    ]

    if not available:
        st.warning("No weeks generated yet.\nRun: `python model.py --week 1`")
        st.stop()

    selected = st.radio("Select Week", available, format_func=lambda w: WEEK_LABELS[w])

# ── Main ──────────────────────────────────────────────────────────────────────
st.title(WEEK_LABELS[selected])

notes_path = OUTPUT_DIR / f"{selected}_notes.html"
quiz_path  = OUTPUT_DIR / f"{selected}_quiz.html"

tab_notes, tab_quiz = st.tabs(["📓 Notes", "📝 Quiz"])

with tab_notes:
    if notes_path.exists():
        components.html(notes_path.read_text(encoding="utf-8"), height=850, scrolling=True)
    else:
        st.info("Notes not generated for this week. Run `python model.py --week X` to generate.")

with tab_quiz:
    if quiz_path.exists():
        components.html(quiz_path.read_text(encoding="utf-8"), height=950, scrolling=True)
    else:
        st.info("Quiz not generated for this week. Run `python model.py --week X` to generate.")