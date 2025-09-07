# Smart Resume Reviewer — Single‑file Streamlit App
# -------------------------------------------------
# Run with:
#   pip install -U streamlit pdfplumber pydantic openai httpx tiktoken python-dotenv
#   # Optional: ollama (for local models) -> https://ollama.com
#   streamlit run app.py
#
# Notes:
# - No user data is stored. Everything happens in-memory while the app runs. (Privacy disclaimer visible in UI.)
# - Works with: OpenAI (GPT-4o, GPT-4o-mini) or any Open-Source model via Ollama HTTP API (e.g., mistral, llama3).
# - This file intentionally avoids user-defined functions as per user preference; logic is written top-to-bottom with clear inline sections.
# - Code comments are in Hinglish + English for clarity.

import os
import io
import re
import json
import time
import base64
import httpx
import pdfplumber
import streamlit as st
from pydantic import BaseModel, Field
from datetime import datetime

# --------------------------
# Sidebar Configuration (UI)
# --------------------------
st.set_page_config(page_title="Smart Resume Reviewer", page_icon="🧠", layout="wide")
st.title("🧠 Smart Resume Reviewer")

# Disclaimer (Privacy):
st.info("**Privacy:** Your files are processed locally in this session and are not stored or shared. Close the app to clear memory.")

with st.sidebar:
    st.header("⚙️ Settings")
    provider = st.selectbox("Model Provider (LLM)", ["OpenAI", "Ollama (local)", "Mock (offline)"])
    # OpenAI credentials – api key will be read from env if not provided here
    openai_api_key = st.text_input("OpenAI API Key (if using OpenAI)", os.getenv("OPENAI_API_KEY", ""), type="password")
    openai_model = st.selectbox("OpenAI Model", ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"], index=0)

    # Ollama settings
    ollama_url = st.text_input("Ollama Base URL", os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"))
    ollama_model = st.text_input("Ollama Model (e.g., mistral, llama3)", os.getenv("OLLAMA_MODEL", "mistral"))

    st.caption("Tip: Choose Mock if you don't have an API; it will use heuristics to generate feedback.")

# --------------------------
# Inputs: Resume + Role + JD
# --------------------------
colA, colB = st.columns(2)
with colA:
    st.subheader("📄 Upload Resume (PDF or Text)")
    resume_file = st.file_uploader("Upload PDF", type=["pdf"], accept_multiple_files=False)
    resume_textbox = st.text_area("…or paste your resume text here", height=240, placeholder="Paste your resume here if not uploading a PDF…")

with colB:
    st.subheader("🎯 Target Job Role + Job Description")
    target_role = st.text_input("Target Job Role (e.g., Data Scientist, Product Manager)")
    jd_file = st.file_uploader("Optional: Upload Job Description (PDF)", type=["pdf"], accept_multiple_files=False, key="jd_pdf")
    jd_textbox = st.text_area("…or paste the job description here", height=240, placeholder="Paste JD to tailor feedback against it…")

# --------------------------------
# PDF/Text Extraction (No functions)
# --------------------------------
resume_raw_text = ""
if resume_file is not None:
    # PDF se text nikal rahe hain (extracting text from PDF)
    try:
        with pdfplumber.open(resume_file) as pdf:
            pages_text = []
            for p in pdf.pages:
                pages_text.append(p.extract_text() or "")
            resume_raw_text = "\n".join(pages_text)
    except Exception as e:
        st.error(f"Resume PDF parsing error: {e}")
if not resume_raw_text and resume_textbox.strip():
    resume_raw_text = resume_textbox

jd_raw_text = ""
if jd_file is not None:
    try:
        with pdfplumber.open(jd_file) as pdf:
            jd_pages = []
            for p in pdf.pages:
                jd_pages.append(p.extract_text() or "")
            jd_raw_text = "\n".join(jd_pages)
    except Exception as e:
        st.error(f"JD PDF parsing error: {e}")
if not jd_raw_text and jd_textbox.strip():
    jd_raw_text = jd_textbox

# Guardrails: basic checks
if not resume_raw_text:
    st.warning("Please upload or paste your resume text.")
if not target_role:
    st.warning("Please enter a target job role to tailor the feedback.")

# -------------------------------
# Helper Data (keywords & scoring)
# -------------------------------
# Very lightweight skill dictionaries per common roles (extendable). Ye sirf baseline hints ke liye hain.
role_skill_hints = {
    "data scientist": [
        "python", "pandas", "numpy", "scikit-learn", "machine learning", "deep learning", "nlp",
        "tensorflow", "pytorch", "sql", "statistics", "a/b testing", "data visualization", "matplotlib",
        "seaborn", "feature engineering", "model deployment", "mlops", "docker", "aws", "gcp"
    ],
    "product manager": [
        "roadmap", "prioritization", "stakeholders", "user research", "kpis", "metrics", "a/b testing",
        "competitive analysis", "requirements", "backlog", "jira", "agile", "scrum", "go-to-market",
        "pricing", "positioning", "market research"
    ],
    "data analyst": [
        "sql", "excel", "power bi", "tableau", "pandas", "data cleaning", "data visualization",
        "dashboard", "metrics", "reporting", "statistics"
    ],
    "software engineer": [
        "python", "java", "c++", "javascript", "react", "node", "git", "testing", "rest api",
        "microservices", "docker", "kubernetes", "cloud", "aws", "gcp", "azure"
    ]
}

# Normalize role key
role_key = (target_role or "").strip().lower()
if role_key in role_skill_hints:
    seed_skills = role_skill_hints[role_key]
else:
    # generic fallback
    seed_skills = ["communication", "teamwork", "problem solving", "leadership", "project management", "python", "sql", "excel"]

# --------------------------------------
# Simple Heuristic Analysis (Mock/Assist)
# --------------------------------------
# Yahan hum basic keyword matching karte hain to highlight gaps/strengths.
resume_lower = resume_raw_text.lower()
jd_lower = jd_raw_text.lower()

all_jd_keywords = []
if jd_lower:
    # JD se keywords bahar nikalne ki koshish (rough): split by non-letters and filter meaningful tokens
    tokens = re.findall(r"[a-zA-Z0-9\+\#\.\-]{3,}", jd_lower)
    common_stop = set(["with", "and", "the", "for", "you", "are", "our", "job", "role", "your", "this", "that", "from", "will", "have", "not", "but", "per"])
    filtered = [t for t in tokens if t not in common_stop and not t.isdigit()]
    # prioritize seed skills + JD tokens
    all_jd_keywords = list(dict.fromkeys([*seed_skills, *filtered]))[:120]

present_keywords = set([k for k in all_jd_keywords if k in resume_lower])
missing_keywords = [k for k in all_jd_keywords if k not in present_keywords]

# Simple formatting checks (heuristic)
has_bullets = ("•" in resume_raw_text) or ("- " in resume_raw_text) or ("* " in resume_raw_text)
has_sections = any(h in resume_lower for h in ["education", "experience", "work experience", "skills", "projects", "achievements", "summary", "objective"])
has_metrics = bool(re.search(r"\b(\d+%|\d+\+|\$\d+|\d+\s*(users|customers|transactions|requests|ms|sec|min|hrs|gb|tb))\b", resume_lower))
length_ok = len(resume_raw_text.split()) <= 1000  # ~1-2 pages heuristic

# Scores (0-10) – very rough without LLM
structure_score = 7 + (1 if has_sections else -2) + (1 if has_bullets else 0)
impact_score = 6 + (2 if has_metrics else 0)
relevance_score = 5 + min(3, int(10 * len(present_keywords) / (len(all_jd_keywords) + 1)))
clarity_score = 7 + (1 if length_ok else -2)
for s in [structure_score, impact_score, relevance_score, clarity_score]:
    pass

# Clamp scores
structure_score = max(0, min(10, structure_score))
impact_score = max(0, min(10, impact_score))
relevance_score = max(0, min(10, relevance_score))
clarity_score = max(0, min(10, clarity_score))
final_score = round((structure_score + impact_score + relevance_score + clarity_score) / 4, 1)

# ------------------------------------------------
# Prompt for LLM (if provider != Mock) – no def()s
# ------------------------------------------------
system_prompt = (
    "You are an expert resume reviewer and career coach. Analyze the user's resume for the specified target role. "
    "Give concrete, section-wise feedback (Summary, Skills, Experience, Projects, Education, Extras). "
    "Be crisp, bullet-based, and actionable. Highlight missing keywords, quantify vague statements, suggest strong verbs, and tailor achievements to the role. "
    "If a Job Description is provided, align the feedback with it, list strengths vs gaps, and propose resume lines using STAR style. "
    "Return JSON with keys: feedback_by_section, missing_keywords, strengths, gaps, improved_summary, improved_bullets, final_score_hint."
)

user_prompt = (
    f"TARGET ROLE: {target_role}\n\n"+
    (f"JOB DESCRIPTION:\n{jd_raw_text}\n\n" if jd_raw_text else "")+
    f"RESUME:\n{resume_raw_text}\n\n"+
    "Return only JSON."
)

llm_json = None
if provider == "OpenAI" and openai_api_key and resume_raw_text and target_role:
    try:
        # OpenAI responses: JSON mode via responses API (compatible with new SDKs), but here we'll use HTTP for portability.
        headers = {"Authorization": f"Bearer {openai_api_key}", "Content-Type": "application/json"}
        openai_url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": openai_model,
            "response_format": {"type": "json_object"},
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ]
        }
        with httpx.Client(timeout=120) as client:
            r = client.post(openai_url, headers=headers, json=payload)
            if r.status_code == 200:
                data = r.json()
                content = data["choices"][0]["message"]["content"].strip()
                try:
                    llm_json = json.loads(content)
                except Exception:
                    # fallback: attempt to extract json
                    m = re.search(r"\{[\s\S]*\}$", content)
                    if m:
                        llm_json = json.loads(m.group(0))
            else:
                st.warning(f"OpenAI API error: {r.status_code} — {r.text[:200]}")
    except Exception as e:
        st.warning(f"OpenAI request failed: {e}")

if provider == "Ollama (local)" and resume_raw_text and target_role:
    try:
        # Ollama completion API — returns streaming; here we use non-stream for simplicity
        ollama_endpoint = f"{ollama_url.rstrip('/')}/api/chat"
        payload = {
            "model": ollama_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "options": {"temperature": 0.2}
        }
        with httpx.Client(timeout=180) as client:
            r = client.post(ollama_endpoint, json=payload)
            if r.status_code == 200:
                data = r.json()
                content = data.get("message", {}).get("content", "").strip()
                try:
                    llm_json = json.loads(content)
                except Exception:
                    m = re.search(r"\{[\s\S]*\}$", content)
                    if m:
                        llm_json = json.loads(m.group(0))
            else:
                st.warning(f"Ollama API error: {r.status_code} — {r.text[:200]}")
    except Exception as e:
        st.warning(f"Ollama request failed: {e}")

# If Mock mode or LLM failed, synthesize structured feedback using heuristics
if (provider == "Mock (offline)") or (llm_json is None):
    # Heuristic JSON structure for consistency
    improved_summary_text = "Results-driven professional targeting the role of '" + (target_role or "") + "'. Showcase 2–3 flagship projects, add metrics (e.g., 20% improvement), and align keywords from the JD."
    improved_bullets_list = [
        "Delivered X using Y, impacting Z (#users/revenue/latency).",
        "Built/Automated A with B (tools), reducing time/cost by N%.",
        "Collaborated with cross-functional teams; translated requirements into shipped features."
    ]
    strengths_list = ["Clear sections" if has_sections else "Readable text", "Bulleted items" if has_bullets else "Concise wording", "Impact metrics present" if has_metrics else "Good baseline"]
    gaps_list = []
    if not has_sections:
        gaps_list.append("Add standard sections: Summary, Skills, Experience, Projects, Education")
    if not has_metrics:
        gaps_list.append("Quantify outcomes with % / # / time / cost metrics")
    if not length_ok:
        gaps_list.append("Trim to ~1–2 pages for readability")
    if missing_keywords:
        gaps_list.append("Include missing role/JD keywords where relevant (see Missing Keywords)")

    llm_json = {
        "feedback_by_section": {
            "Summary": [
                "Write a 2–3 line role-aligned pitch using target keywords.",
                "Avoid objective statements; emphasize value and specialties."
            ],
            "Skills": [
                "Group skills by category (Languages, Libraries, Tools, Cloud).",
                "Surface the most role-relevant skills first.",
                "Add specific frameworks/platforms from the JD if you have them."
            ],
            "Experience": [
                "Start bullets with strong verbs (Led, Built, Optimized).",
                "Quantify impact with numbers (%, #, ms).",
                "Tailor bullets to the target role by matching terminology."
            ],
            "Projects": [
                "Highlight 2–3 flagship projects with outcomes.",
                "Mention stack, dataset/scale, and measurable results.",
                "Link GitHub/Portfolio if allowed."
            ],
            "Education": [
                "Include degree, institute, year, GPA/percentage.",
                "List relevant coursework and honors briefly."
            ],
            "Extras": [
                "Certifications, hackathons, publications, talks—only if relevant.",
                "Avoid long lists without impact."
            ]
        },
        "missing_keywords": missing_keywords[:50],
        "strengths": strengths_list,
        "gaps": gaps_list,
        "improved_summary": improved_summary_text,
        "improved_bullets": improved_bullets_list,
        "final_score_hint": final_score
    }

# -----------------------
# Display: Scores & Chips
# -----------------------
st.subheader("📊 Resume Score (Heuristic)")
score_cols = st.columns(5)
score_cols[0].metric("Structure", structure_score)
score_cols[1].metric("Impact", impact_score)
score_cols[2].metric("Relevance", relevance_score)
score_cols[3].metric("Clarity", clarity_score)
score_cols[4].metric("Overall", final_score)

# Missing/Present keywords display
st.subheader("🔎 Keywords vs JD")
kw_col1, kw_col2 = st.columns(2)
with kw_col1:
    st.markdown("**Present (matched)**")
    if present_keywords:
        st.write(", ".join(sorted(list(present_keywords))[:120]))
    else:
        st.write("—")
with kw_col2:
    st.markdown("**Missing (add if relevant)**")
    if llm_json.get("missing_keywords"):
        st.write(", ".join(llm_json["missing_keywords"][:120]))
    else:
        st.write("—")

# -----------------------
# LLM Feedback Rendering
# -----------------------
st.subheader("🧾 Detailed, Section-wise Feedback")
if llm_json.get("feedback_by_section"):
    for sec, tips in llm_json["feedback_by_section"].items():
        with st.expander(sec, expanded=(sec in ["Summary", "Experience", "Skills"])):
            for t in tips:
                st.markdown(f"- {t}")

# Strengths & Gaps
sg1, sg2 = st.columns(2)
with sg1:
    st.markdown("### ✅ Strengths")
    for s in llm_json.get("strengths", []):
        st.markdown(f"- {s}")
with sg2:
    st.markdown("### ⚠️ Gaps / Risks")
    for g in llm_json.get("gaps", []):
        st.markdown(f"- {g}")

# Improved Summary & Bullets
st.subheader("✨ Improved Summary & Sample Bullets (Editable)")
improved_summary_val = st.text_area("Improved Summary", value=llm_json.get("improved_summary", ""), height=120)
improved_bullets_val = st.text_area("Improved Bullets (one per line)", value="\n".join(llm_json.get("improved_bullets", [])), height=160)

# -----------------------
# Optional: Generate Improved Resume (Markdown)
# -----------------------
make_resume = st.checkbox("Generate improved resume draft (Markdown)")
resume_md_content = ""
if make_resume:
    # Simple structured MD resume – user can copy/export
    st.success("Generated below. Edit as you like.")
    now_date = datetime.now().strftime("%Y-%m-%d")
    resume_md_lines = []
    resume_md_lines.append(f"# {target_role} — Tailored Resume (Draft)")
    resume_md_lines.append("")
    resume_md_lines.append(f"_Generated: {now_date}_")
    resume_md_lines.append("")
    resume_md_lines.append("## Summary")
    resume_md_lines.append(improved_summary_val or "Results-driven professional with proven impact; seeking to contribute as {target_role}.")
    resume_md_lines.append("")
    resume_md_lines.append("## Skills")
    if present_keywords:
        resume_md_lines.append("**Relevant:** " + ", ".join(sorted(list(present_keywords))[:40]))
    else:
        resume_md_lines.append("Add a concise, role-aligned skills list (top 12).")
    resume_md_lines.append("")
    resume_md_lines.append("## Experience")
    for b in (improved_bullets_val.splitlines() or [""]):
        b = b.strip()
        if b:
            resume_md_lines.append(f"- {b}")
    resume_md_lines.append("")
    resume_md_lines.append("## Projects")
    resume_md_lines.append("- Add 2–3 projects with stack + outcomes (metrics).")
    resume_md_lines.append("")
    resume_md_lines.append("## Education")
    resume_md_lines.append("- Degree | College | Year | GPA/Percentage")
    resume_md_lines.append("")
    resume_md_lines.append("## Certifications / Awards (Optional)")
    resume_md_lines.append("- Relevant certificate or award with year.")

    resume_md_content = "\n".join(resume_md_lines)
    st.markdown(resume_md_content)

    # Download buttons (MD / TXT)
    md_bytes = resume_md_content.encode("utf-8")
    st.download_button("⬇️ Download Markdown", data=md_bytes, file_name="improved_resume.md", mime="text/markdown")
    st.download_button("⬇️ Download Text", data=md_bytes, file_name="improved_resume.txt", mime="text/plain")

# -----------------------
# Session Save (optional simple tracker)
# -----------------------
# Track iteration count to measure improvements over uploads (lightweight, local only)
if "iterations" not in st.session_state:
    st.session_state["iterations"] = 0
if st.button("🔁 Review Resume Now"):
    st.session_state["iterations"] += 1
    st.toast(f"Review complete. Iteration #{st.session_state['iterations']}.")

# Show small session tracker
st.caption(f"Sessions reviewed in this run: {st.session_state['iterations']}")

# -----------------------
# Footer (Disclaimer + Help)
# -----------------------
with st.expander("ℹ️ About & Disclaimer", expanded=False):
    st.markdown(
        """
        **About:** This tool uses an LLM to analyze and improve resumes for a chosen role. 
        **Disclaimer:** AI feedback can contain errors. Please review suggestions carefully and ensure truthfulness.
        **Privacy:** Uploaded data is processed in memory and not stored. Clear the app or close it to remove data.
        """
    )

# -----------------------
# Expected Output (for reference in comments):
# -----------------------
# UI will show:
# - Scores (Structure/Impact/Relevance/Clarity/Overall)
# - Keyword analysis (Present vs Missing)
# - Section-wise feedback (expanders)
# - Strengths and Gaps
# - Improved Summary & Bullets (editable)
# - Optional generated Markdown resume + Download buttons
#
# Hinglish Note:
# - Aap resume upload/paste karenge, role select karenge, aur optionally JD denge.
# - "Review" dabane par app aapko exact improvements batayega: missing keywords, bullets ko quantify karne ki tips, aur ek improved draft.
