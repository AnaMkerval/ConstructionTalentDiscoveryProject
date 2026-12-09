import logging
import os
from html import escape

import streamlit as st

from services.gemini_service import (
    analyze_role,
    generate_search_queries
)
from services.search_service import search_public_web
from services.candidate_service import MAX_CANDIDATES, extract_candidates
from services.ranking_service import score_and_rank, unrecognized_city
from services.candidate_identity import assign_candidate_ids
from services.storage import NOT_RELEVANT_REASONS, NOTE_MAX_LENGTH, Storage
from services.auth import check_identity, email_set, issuer_from_metadata_url, normalize_email
from services.api_keys import (
    GEMINI_KEY_NAME,
    MissingApiKeyError,
    gemini_key
)
from services.document_service import (
    MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    DocumentError,
    build_role_description,
    extract_document_text
)


logger = logging.getLogger(__name__)

BRIGHT_SKY_SITE = "https://www.brightskyrecruiting.com"
BRIGHT_SKY_LINKEDIN = "https://www.linkedin.com/company/bright-sky-recruiting/"

# Credited in the footer. Edit names here.
TEAM = [
    {"name": "Ana Mkervalishvili", "github": "AnaMkerval", "role": "Role analysis, search strategy and ranking"},
    {"name": "Zhongyu Hu", "github": "Zzznrz", "role": "Candidate extraction, source validation and pipeline reliability"},
    {"name": "Jake Recharte", "github": "JakeRecharte", "role": "Front-end, saved candidates and sign-in"},
]

# Score parts in searches stored before issue #15, when each part was a
# plain number out of a fixed maximum.
LEGACY_SCORE_PARTS = [
    ("role_match", "Role match", 25),
    ("required_experience", "Required experience", 35),
    ("project_type", "Project type", 20),
    ("location", "Location", 10),
    ("public_evidence", "Public evidence", 10),
]


st.set_page_config(
    page_title="Construction Talent Discovery",
    page_icon=":material/construction:",
    layout="wide"
)


STYLES = """
<style>
:root {
    --bs-navy: #1B1464;
    --bs-sky: #29AAE3;
    --bs-sky-deep: #1C8FC4;
    --bs-orange: #FF7D2D;
    --bs-ink: #14123A;
    --bs-muted: #5B5F7A;
    --bs-line: #E3E6EE;
    --bs-paper: #FBFAF7;
    /* System fonts only: no font files are fetched from third parties. */
    --bs-display: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

/* Page frame */
header[data-testid="stHeader"] { background: transparent; }
.block-container { max-width: 1120px; padding-top: 1.25rem; padding-bottom: 0; }
[data-testid="stAppViewContainer"] {
    background:
        radial-gradient(900px 420px at 85% -120px, rgba(41,170,227,.16), transparent 70%),
        radial-gradient(700px 360px at -10% 80px, rgba(255,125,45,.08), transparent 70%),
        var(--bs-paper);
}

/* Small shared pieces */
.bs-eyebrow {
    font-size: .74rem; font-weight: 700; letter-spacing: .14em;
    text-transform: uppercase; color: var(--bs-orange); margin-bottom: .6rem;
}
.bs-pill {
    display: inline-flex; align-items: center; gap: .35rem;
    padding: .2rem .65rem; border-radius: 999px;
    font-size: .74rem; font-weight: 600; letter-spacing: .02em;
    background: #EEF0F7; color: var(--bs-navy); white-space: nowrap;
}
.bs-pill.sky { background: #E8F6FC; color: #1C76A3; }
.bs-pill.orange { background: #FFF1E7; color: #B4501A; }
.bs-muted { color: var(--bs-muted); }
.bs-note {
    margin: .4rem 0 0; padding: .45rem .7rem; border-left: 3px solid #B4501A;
    background: #FFF8F2; font-size: .86rem; white-space: pre-wrap;
}

/* Nav */
.bs-nav { display: flex; align-items: center; gap: .75rem; min-height: 44px; }
.bs-nav .bs-word { font-family: var(--bs-display); font-weight: 800; font-size: 1.05rem; color: var(--bs-navy); letter-spacing: -.01em; }
.bs-nav .bs-word span { color: var(--bs-sky-deep); }
.st-key-nav_saved { display: flex; flex-direction: row; justify-content: flex-end; }

/* Hero */
.bs-hero { padding: 3.5rem 0 2.5rem; }
.bs-hero h1 {
    font-family: var(--bs-display); font-weight: 800; color: var(--bs-navy);
    font-size: clamp(2.4rem, 5.2vw, 4rem); line-height: 1.04; letter-spacing: -.03em;
    margin: 0 0 1.1rem; padding: 0; max-width: 15ch;
}
.bs-hero h1 em { font-style: normal; color: var(--bs-sky); }
.bs-hero p.lede { font-size: 1.15rem; line-height: 1.55; color: var(--bs-muted); max-width: 46rem; margin: 0; }

/* Search panel */
.st-key-search_panel {
    background: #fff; border: 1px solid var(--bs-line); border-radius: 20px;
    padding: 1.75rem 1.75rem 1.5rem;
    box-shadow: 0 1px 2px rgba(27,20,100,.04), 0 12px 32px -12px rgba(27,20,100,.12);
}
.st-key-search_panel h3 { font-family: var(--bs-display); color: var(--bs-navy); letter-spacing: -.02em; padding-top: 0; }
.st-key-find_button button { padding: .6rem 1.6rem; font-weight: 600; }
.st-key-find_button button:hover { background: var(--bs-sky-deep); border-color: var(--bs-sky-deep); color: #fff; }

/* Results */
.bs-results-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 1rem; margin: 3rem 0 .25rem; flex-wrap: wrap; }
.bs-results-head h2 { font-family: var(--bs-display); font-weight: 800; color: var(--bs-navy); letter-spacing: -.025em; margin: 0; padding: 0; }

div[class*="st-key-cand_"] {
    background: #fff; border: 1px solid var(--bs-line); border-radius: 18px;
    padding: 1.4rem 1.5rem 1.1rem; transition: box-shadow .15s ease, border-color .15s ease;
}
div[class*="st-key-cand_"]:hover { border-color: #CFE9F7; box-shadow: 0 10px 30px -14px rgba(27,20,100,.18); }

/* Saved candidates, filed by search: the whole card toggles its list */
div[class*="st-key-saved_search_"] {
    position: relative; background: #fff; border: 1px solid var(--bs-line); border-radius: 16px;
    padding: 1rem 1.25rem; gap: 0; transition: box-shadow .15s ease, border-color .15s ease;
}
div[class*="st-key-saved_search_"]:hover { border-color: #CFE9F7; box-shadow: 0 10px 30px -14px rgba(27,20,100,.18); }
div[class*="st-key-saved_toggle_"] { position: absolute; inset: 0; margin: 0; z-index: 1; }
div[class*="st-key-saved_toggle_"] button { width: 100%; height: 100%; opacity: 0; cursor: pointer; }
div[class*="st-key-saved_toggle_"] button:focus-visible { opacity: 1; background: transparent; }
div[class*="st-key-saved_list_"] { padding-left: 1rem; border-left: 3px solid #E8F6FC; margin-left: .5rem; }
.bs-saved-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
.bs-saved-head h4 { font-family: var(--bs-display); font-weight: 800; font-size: 1.1rem; color: var(--bs-navy); margin: 0 0 .15rem; padding: 0; letter-spacing: -.01em; }
.bs-saved-head p { margin: 0; color: var(--bs-muted); font-size: .88rem; }
.bs-saved-side { display: flex; align-items: center; gap: .75rem; flex-shrink: 0; }
.bs-chevron { font-size: 1.3rem; line-height: 1; color: var(--bs-navy); transition: transform .15s ease; }
.bs-chevron.open { transform: rotate(180deg); }

.bs-cand-head { display: flex; gap: 1.25rem; align-items: flex-start; justify-content: space-between; }
.bs-cand-head h3 { font-family: var(--bs-display); font-weight: 800; font-size: 1.4rem; color: var(--bs-navy); margin: 0 0 .2rem; padding: 0; letter-spacing: -.02em; }
.bs-cand-head .bs-identity { color: var(--bs-ink); margin: 0 0 .55rem; }
.bs-tags { display: flex; gap: .4rem; flex-wrap: wrap; }
.bs-score { text-align: center; min-width: 88px; }
.bs-score b { display: block; font-family: var(--bs-display); font-size: 2.3rem; font-weight: 800; line-height: 1; letter-spacing: -.04em; }
.bs-score span { font-size: .68rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: var(--bs-muted); }
.bs-score.high b { color: var(--bs-sky-deep); }
.bs-score.mid b { color: var(--bs-orange); }
.bs-score.low b { color: #8A8FA8; }

.bs-summary { margin: 1rem 0 .25rem; line-height: 1.6; color: var(--bs-ink); }

.bs-bars { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .9rem 1.4rem; margin: .5rem 0 .4rem; }
.bs-bars.legacy { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.bs-bar.na label, .bs-bar.na label b { color: #A9ADC2; font-weight: 500; }
.bs-bar.na .track { background: repeating-linear-gradient(90deg, #EEF0F7 0 6px, transparent 6px 10px); }
.bs-score-note { font-size: .78rem; color: var(--bs-muted); margin: 0 0 .4rem; }
.bs-bar label { display: flex; justify-content: space-between; font-size: .72rem; font-weight: 600; color: var(--bs-muted); margin-bottom: .3rem; gap: .25rem; }
.bs-bar label b { color: var(--bs-navy); }
.bs-bar .track { height: 6px; border-radius: 999px; background: #EEF0F7; overflow: hidden; }
.bs-bar .fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--bs-sky), var(--bs-navy)); }

.bs-item { padding: .7rem 0; border-bottom: 1px solid #F0F1F6; }
.bs-item:last-child { border-bottom: 0; }
.bs-item b { color: var(--bs-navy); }
.bs-item p { margin: .2rem 0 0 1.3rem; color: var(--bs-muted); font-size: .92rem; line-height: 1.5; }
.bs-item a { font-size: .82rem; font-weight: 600; word-break: break-all; color: var(--bs-sky-deep); text-decoration: none; }
.bs-item a:hover { color: var(--bs-navy); text-decoration: underline; }
.bs-mark { display: inline-block; width: 1.3rem; font-weight: 800; }
.bs-mark.fact { color: var(--bs-sky-deep); }
.bs-mark.infer { color: var(--bs-orange); }
.bs-mark.unknown { color: #8A8FA8; }

/* Footer: full-bleed navy band */
.bs-footer {
    margin: 5rem calc(50% - 50vw) 0; padding: 3.5rem calc(50vw - 50%) 2rem;
    background: var(--bs-navy); color: #C9CBE6;
}
.bs-footer-grid { display: grid; grid-template-columns: 1.4fr 1fr 1.4fr; gap: 2.5rem; max-width: 1120px; margin: 0 auto; }
.bs-footer .bs-word { font-family: var(--bs-display); font-weight: 800; font-size: 1.2rem; color: #fff; letter-spacing: -.01em; }
.bs-footer .bs-word span { color: var(--bs-sky); }
.bs-footer h4 { color: #fff; font-family: var(--bs-display); font-size: .78rem; letter-spacing: .14em; text-transform: uppercase; margin: 0 0 .9rem; padding: 0; }
.bs-footer p { margin: .9rem 0 0; line-height: 1.55; font-size: .92rem; }
.bs-footer a { color: #fff; text-decoration: none; }
.bs-footer a:hover { color: var(--bs-sky); }
.bs-footer ul { list-style: none; margin: 0; padding: 0; }
.bs-footer li { margin: 0 0 .6rem; font-size: .92rem; }
.bs-footer li small { display: block; color: #9EA2CC; font-size: .8rem; }
.bs-credit {
    max-width: 1120px; margin: 2.75rem auto 0; padding-top: 1.25rem;
    border-top: 1px solid rgba(255,255,255,.14);
    display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; font-size: .85rem;
}
.bs-credit strong { color: #fff; }
.bs-credit .dot { color: var(--bs-orange); }

.bs-privacy {
    max-width: 1120px; margin: 2.5rem auto 0; padding-top: 1.5rem;
    border-top: 1px solid rgba(255,255,255,.14);
}
.bs-privacy ul { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .4rem 2.5rem; }
.bs-privacy li { font-size: .85rem; line-height: 1.55; color: #C9CBE6; margin: 0; }
.bs-privacy li b { color: #fff; font-weight: 600; }

@media (max-width: 760px) {
    .bs-privacy ul { grid-template-columns: 1fr; }
    .bs-bars, .bs-bars.legacy { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .bs-footer-grid { grid-template-columns: 1fr; }
}
</style>
"""

st.html(STYLES)


if "candidates" not in st.session_state:
    st.session_state.candidates = []

if "saved_ids" not in st.session_state:
    # IDs of the candidates saved from the current search.
    st.session_state.saved_ids = set()

if "feedback_details" not in st.session_state:
    # {candidate_id: {"reason", "note"}} for Not relevant ratings that have them.
    st.session_state.feedback_details = {}

if "document" not in st.session_state:
    # {"file_id", "name", "method", "page_count", "truncated"}
    st.session_state.document = None


DECISION_LABELS = {
    "relevant": "Relevant",
    "not_relevant": "Not relevant",
}


@st.cache_resource(show_spinner=False)
def get_storage():
    return Storage()


storage = get_storage()


def current_search_id():
    search_id = st.session_state.search_id
    if not search_id:
        st.toast("This search wasn't saved, so choices can't be recorded.", icon=":material/error:")
    return search_id


def toggle_save(candidate_id):
    """Save or unsave a candidate from the current search. Ratings are untouched."""

    search_id = current_search_id()
    if not search_id:
        return

    try:
        if candidate_id in st.session_state.saved_ids:
            storage.unsave_from_search(user, search_id, candidate_id)
            st.session_state.saved_ids.discard(candidate_id)
        else:
            storage.save(user, search_id, candidate_id)
            st.session_state.saved_ids.add(candidate_id)
    except Exception:
        st.toast("Couldn't save that choice. Please try again.", icon=":material/error:")
        return

    st.session_state.saved_count = None


def record_feedback(candidate_id, decision, reason=None, note=None):
    """Toggle a rating for the current search and store it. Saves are untouched."""

    search_id = current_search_id()
    if not search_id:
        return

    try:
        if st.session_state.feedback.get(candidate_id) == decision:
            storage.clear_feedback(user, search_id, candidate_id)
            st.session_state.feedback.pop(candidate_id, None)
            st.session_state.feedback_details.pop(candidate_id, None)
        else:
            storage.set_feedback(user, search_id, candidate_id, decision, reason=reason, note=note)
            st.session_state.feedback[candidate_id] = decision
            note = (note or "").strip() or None
            if reason or note:
                st.session_state.feedback_details[candidate_id] = {"reason": reason, "note": note}
            else:
                st.session_state.feedback_details.pop(candidate_id, None)
    except Exception:
        st.toast("Couldn't save that choice. Please try again.", icon=":material/error:")


@st.dialog("Mark as not relevant")
def ask_not_relevant_reason(candidate_id, name):
    """Ask why before marking a candidate Not relevant. The reason is optional."""

    st.html(f"<p>Why isn't <b>{escape(str(name))}</b> a fit for this search?</p>")
    reason = st.pills(
        "Reason",
        options=list(NOT_RELEVANT_REASONS),
        format_func=NOT_RELEVANT_REASONS.get,
        key=f"reason_{candidate_id}",
        label_visibility="collapsed",
    )
    note = st.text_area(
        "Note",
        key=f"note_{candidate_id}",
        max_chars=NOTE_MAX_LENGTH,
        placeholder="Anything else? For example, retired in 2023.",
    )
    st.caption("Both optional. They help us check and improve the ranking.")

    if st.button("Mark not relevant", type="primary", icon=":material/thumb_down:", width="stretch"):
        record_feedback(candidate_id, "not_relevant", reason=reason, note=note)
        st.rerun()


def safe_url(url):
    """Only let http(s) links from scraped data into an href."""
    url = str(url or "").strip()
    if url.lower().startswith(("http://", "https://")):
        return escape(url, quote=True)
    return ""


def source_link(url, label):
    href = safe_url(url)
    if not href:
        return ""
    return (
        f'<a href="{href}" target="_blank" rel="noopener noreferrer">'
        f"{escape(str(label))} ↗</a>"
    )


def score_class(score):
    if score >= 70:
        return "high"
    if score >= 45:
        return "mid"
    return "low"


def render_score_parts(parts, score):
    """Bars for each part of the score. Parts that don't apply show N/A."""

    bars = []
    for value in parts:
        label = escape(str(value.get("label", "")))
        detail = escape(str(value.get("detail", "")), quote=True)
        maximum = value.get("max") or 0
        if not value.get("applicable") or maximum <= 0:
            bars.append(
                f'<div class="bs-bar na" title="{detail}"><label>{label}<b>N/A</b></label>'
                '<div class="track"></div></div>'
            )
            continue
        points = value.get("points") or 0
        pct = max(0, min(100, round(100 * points / maximum)))
        bars.append(
            f'<div class="bs-bar" title="{detail}"><label>{label}<b>{points:g}/{maximum}</b></label>'
            f'<div class="track"><div class="fill" style="width:{pct}%"></div></div></div>'
        )

    applicable = [value for value in parts if value.get("applicable")]
    possible = sum(value.get("max") or 0 for value in applicable)
    earned = sum(value.get("points") or 0 for value in applicable)
    note = ""
    if len(applicable) < len(parts):
        note = (
            f'<p class="bs-score-note">{earned:g} of {possible:g} points for the parts '
            f"that apply to this role, rescaled to {escape(str(score))}/100. "
            "Hover over a part for details.</p>"
        )

    st.html(f'<div class="bs-bars">{"".join(bars)}</div>{note}')


def render_legacy_score_parts(score_explanation):
    """Score bars for searches stored before the score had N/A parts."""

    bars = []
    for field, label, maximum in LEGACY_SCORE_PARTS:
        value = score_explanation.get(field, 0) or 0
        pct = max(0, min(100, round(100 * value / maximum)))
        bars.append(
            f'<div class="bs-bar"><label>{label}<b>{escape(str(value))}/{maximum}</b></label>'
            f'<div class="track"><div class="fill" style="width:{pct}%"></div></div></div>'
        )
    st.html(f'<div class="bs-bars legacy">{"".join(bars)}</div>')


def render_items(items, mark_class, mark, title_field="", body_field="", link_label=""):
    """Render a list of evidence items. Every value is escaped: it comes from the web."""
    rows = []
    for item in items:
        if isinstance(item, dict):
            title = item.get(title_field, "")
            body = item.get(body_field, "") if body_field else ""
            link = source_link(item.get("source_url", ""), link_label) if link_label else ""
        else:
            title, body, link = item, "", ""
        rows.append(
            '<div class="bs-item">'
            f'<span class="bs-mark {mark_class}">{mark}</span>'
            f"<b>{escape(str(title))}</b>"
            + (f"<p>{escape(str(body))}</p>" if body else "")
            + (f"<p>{link}</p>" if link else "")
            + "</div>"
        )
    st.html("".join(rows))


def render_candidate(candidate, index, show_buttons=True, key_suffix="saved"):
    """A candidate card. With show_buttons, it's in the current search's results;
    without, it's in the Saved list, filed under one search (key_suffix keeps the
    same person's cards apart when they were saved for more than one search)."""

    name = candidate.get("name", "Unnamed candidate")
    score = candidate.get("match_score", 0) or 0
    cid = candidate.get("id") or f"idx{index}"
    if show_buttons:
        saved = cid in st.session_state.saved_ids
        decision = st.session_state.feedback.get(cid)
        details = st.session_state.feedback_details.get(cid) or {}
    else:
        saved, decision, details = True, None, {}
    current_feedback = DECISION_LABELS.get(decision)
    if decision == "not_relevant" and details.get("reason") in NOT_RELEVANT_REASONS:
        current_feedback += f" · {NOT_RELEVANT_REASONS[details['reason']]}"
    note = details.get("note") if decision == "not_relevant" else None
    sources = candidate.get("sources", []) or []

    with st.container(key=f"cand_{cid}_{'list' if show_buttons else key_suffix}"):

        tags = []
        if candidate.get("location"):
            tags.append(f'<span class="bs-pill">📍 {escape(str(candidate["location"]))}</span>')
        tags.append(f'<span class="bs-pill">{len(sources)} source{"s" if len(sources) != 1 else ""}</span>')
        if saved:
            tags.append('<span class="bs-pill sky">Saved</span>')
        if current_feedback:
            tone = "orange" if decision == "not_relevant" else "sky"
            tags.append(f'<span class="bs-pill {tone}">{escape(current_feedback)}</span>')
        note_html = f'<p class="bs-note">Note: {escape(str(note))}</p>' if note else ""

        identity = candidate.get("professional_identity", "Construction professional")
        summary = candidate.get("match_summary", "No summary available.")

        st.html(
            f"""
            <div class="bs-cand-head">
              <div>
                <h3>{escape(str(name))}</h3>
                <p class="bs-identity">{escape(str(identity))}</p>
                <div class="bs-tags">{''.join(tags)}</div>
              </div>
              <div class="bs-score {score_class(score)}">
                <b>{escape(str(score))}</b><span>Match / 100</span>
              </div>
            </div>
            <p class="bs-summary">{escape(str(summary))}</p>
            {note_html}
            """
        )

        score_explanation = candidate.get("score_explanation", {}) or {}
        score_parts = [
            value for value in score_explanation.values() if isinstance(value, dict)
        ]
        if score_parts:
            render_score_parts(score_parts, score)
        elif score_explanation:
            render_legacy_score_parts(score_explanation)

        verified_facts = candidate.get("verified_facts", []) or []
        inferences = candidate.get("reasonable_inferences", []) or []
        unknowns = candidate.get("unknowns", []) or []
        match_reasons = candidate.get("match_reasons", []) or []
        concerns = candidate.get("concerns", []) or []
        experience = [
            role for role in candidate.get("experience", []) or []
            if isinstance(role, dict)
        ]

        with st.expander("Evidence and sources", icon=":material/fact_check:"):
            facts_tab, history_tab, inferences_tab, unknowns_tab, reasons_tab, sources_tab = st.tabs([
                f"Verified facts ({len(verified_facts)})",
                f"Work history ({len(experience)})",
                f"Inferences ({len(inferences)})",
                f"Unknowns ({len(unknowns)})",
                "Why it matches",
                f"Sources ({len(sources)})",
            ])
            with facts_tab:
                if verified_facts:
                    render_items(verified_facts, "fact", "✓", "claim", "evidence", "Open evidence source")
                else:
                    st.caption("No verified facts found.")
            with history_tab:
                if experience:
                    render_items(
                        [
                            {
                                "title": " at ".join(
                                    part for part in (
                                        str(role.get("title") or "").strip(),
                                        str(role.get("employer") or "").strip(),
                                    ) if part
                                ),
                                "dates": " – ".join(
                                    part for part in (
                                        str(role.get("start") or "").strip(),
                                        str(role.get("end") or "").strip(),
                                    ) if part
                                ) or "No dates given",
                                "source_url": role.get("source_url", ""),
                            }
                            for role in experience
                        ],
                        "fact", "✓", "title", "dates", "Open source"
                    )
                else:
                    st.caption("No dated roles found.")
            with inferences_tab:
                if inferences:
                    render_items(inferences, "infer", "~", "claim", "reasoning", "Open source")
                else:
                    st.caption("No inferences.")
            with unknowns_tab:
                if unknowns:
                    render_items(unknowns, "unknown", "?")
                else:
                    st.caption("Nothing flagged as unknown.")
            with reasons_tab:
                if score_parts:
                    render_items(
                        [
                            {"label": value.get("label", ""), "detail": value.get("detail", "")}
                            for value in score_parts
                        ],
                        "fact", "•", "label", "detail"
                    )
                if match_reasons:
                    render_items(match_reasons, "fact", "•")
                elif not score_parts:
                    st.caption("No match reasons given.")
            with sources_tab:
                links = [source_link(url, url) for url in sources]
                links = [f'<div class="bs-item">{link}</div>' for link in links if link]
                if links:
                    st.html("".join(links))
                else:
                    st.caption("No sources listed.")

        for concern in concerns:
            st.warning(f"**Verify:** {concern}", icon=":material/report:")

        if show_buttons:
            choices = [
                ("saved", "Saved" if saved else "Save", ":material/bookmark:", "save", saved),
                ("relevant", "Relevant", ":material/thumb_up:", "relevant", decision == "relevant"),
                ("not_relevant", "Not relevant", ":material/thumb_down:", "irrelevant",
                 decision == "not_relevant"),
            ]
            columns = st.columns([1, 1, 1, 2])
            for column, (value, label, icon, prefix, active) in zip(columns, choices):
                with column:
                    if st.button(
                        label,
                        key=f"{prefix}_{cid}",
                        icon=icon,
                        type="primary" if active else "secondary",
                        help="Click again to undo" if active else None,
                        width="stretch"
                    ):
                        if value == "saved":
                            toggle_save(cid)
                            st.rerun()
                        elif value == "not_relevant" and not active:
                            ask_not_relevant_reason(cid, name)
                        else:
                            record_feedback(cid, value)
                            st.rerun()


def search_heading(search):
    """(title, details) for a saved search's card: what the role was, where and when."""

    title = (search.get("title") or "").strip()
    if not title:
        first_line = (search.get("role_description") or "").strip().splitlines()
        title = first_line[0] if first_line else "Search"
    if len(title) > 70:
        title = title[:67].rstrip() + "…"
    location = (search.get("location") or "").strip()
    searched_at = search.get("searched_at")
    when = f"Searched {searched_at:%b} {searched_at.day}, {searched_at.year}" if searched_at else ""
    return title, " · ".join(part for part in (location, when) if part)


@st.dialog("Saved candidates", width="large", on_dismiss="rerun")
def show_saved_candidates():

    try:
        groups = storage.saved_by_search(user)
    except Exception:
        st.error("Couldn't load saved candidates. Please try again.")
        return

    if not groups:
        st.info("You have not saved any candidates yet.")
        return

    open_searches = st.session_state.setdefault("open_saved_searches", set())
    st.caption(
        f"{len(groups)} search{'es' if len(groups) != 1 else ''} with saved candidates. "
        "Click a search to see who you saved for it."
    )

    for group in groups:
        search = group["search"]
        search_id = search["search_id"]
        entries = group["candidates"]
        is_open = search_id in open_searches
        title, details = search_heading(search)
        count = len(entries)

        with st.container(key=f"saved_search_{search_id}"):
            st.html(
                f"""
                <div class="bs-saved-head">
                  <div>
                    <h4>{escape(title)}</h4>
                    <p>{escape(details)}</p>
                  </div>
                  <div class="bs-saved-side">
                    <span class="bs-pill sky">{count} saved candidate{"s" if count != 1 else ""}</span>
                    <span class="bs-chevron{" open" if is_open else ""}">⌄</span>
                  </div>
                </div>
                """
            )
            if st.button(
                f"{'Hide' if is_open else 'Show'} saved candidates for {title}",
                key=f"saved_toggle_{search_id}",
            ):
                open_searches.symmetric_difference_update({search_id})
                st.rerun(scope="fragment")

        if not is_open:
            continue

        with st.container(key=f"saved_list_{search_id}"):
            for index, entry in enumerate(entries):
                candidate = entry["candidate"]
                candidate_id = candidate.get("id")
                render_candidate(candidate, index, show_buttons=False, key_suffix=f"saved_{search_id}")

                if st.button(
                    "Remove from this search",
                    key=f"unsave_{search_id}_{candidate_id or index}",
                    icon=":material/bookmark_remove:",
                ):
                    try:
                        storage.unsave_from_search(user, search_id, candidate_id)
                        if search_id == st.session_state.search_id:
                            st.session_state.saved_ids.discard(candidate_id)
                        st.session_state.saved_count = None
                    except Exception:
                        st.toast("Couldn't remove that candidate. Please try again.", icon=":material/error:")
                    st.rerun(scope="fragment")


def is_invalid_key_error(error):
    message = str(error).lower()
    return "api key not valid" in message or "api_key_invalid" in message


SETUP_MESSAGE = (
    "Search isn't set up yet: this site has no Gemini API key. "
    f"The site administrator needs to add {GEMINI_KEY_NAME} to the deployment's secrets."
)


def render_footer():
    team_items = "".join(
        f'<li><a href="https://github.com/{escape(member["github"])}" target="_blank" '
        f'rel="noopener noreferrer">{escape(member["name"])}</a>'
        f'<small>{escape(member["role"])}</small></li>'
        for member in TEAM
    )

    st.html(
        f"""
        <footer class="bs-footer">
          <div class="bs-footer-grid">
            <div>
              <div class="bs-word">Construction <span>Talent Discovery</span></div>
              <p>Helps recruiters find construction professionals by the projects
                 they have built, not only the titles they hold.</p>
            </div>
            <div>
              <h4>Bright Sky Recruiting</h4>
              <ul>
                <li><a href="{BRIGHT_SKY_SITE}" target="_blank" rel="noopener noreferrer">brightskyrecruiting.com ↗</a></li>
                <li><a href="{BRIGHT_SKY_LINKEDIN}" target="_blank" rel="noopener noreferrer">LinkedIn ↗</a></li>
                <li><a href="tel:+18583650463">858-365-0463</a></li>
              </ul>
            </div>
            <div>
              <h4>Team</h4>
              <ul>{team_items}</ul>
            </div>
          </div>
          <section class="bs-privacy" aria-labelledby="bs-privacy-title">
            <h4 id="bs-privacy-title">Privacy</h4>
            <ul>
              <li><b>Your data.</b> Your searches, the candidates they found and your
                  feedback are stored under your work email. Other recruiters can't see them.</li>
              <li><b>Cookies.</b> One sign-in cookie (up to 30 days) and one security cookie,
                  both essential. No tracking, advertising or usage statistics.</li>
              <li><b>Processing.</b> Role descriptions and public web pages are sent to Google
                  Gemini and to a web search service (Tavily or DuckDuckGo) to find and
                  summarize candidates.</li>
              <li><b>Candidates.</b> Candidate details come from public sources. To have a
                  person's information removed, contact Bright Sky Recruiting at
                  <a href="tel:+18583650463">858-365-0463</a>.</li>
            </ul>
          </section>
          <div class="bs-credit">
            <span>Created for <strong>Bright Sky Recruiting</strong> by <strong>SDSU AI Club Team</strong></span>
            <span>A research assistant, not a decision maker <span class="dot">●</span> verify every result</span>
          </div>
        </footer>
        """
    )


# ---------------------------------------------------------------- Sign-in

def secrets_section(name):
    try:
        return st.secrets.get(name)
    except Exception:
        # No secrets file at all.
        return None


def auth_providers():
    """st.login providers set up in secrets: None for a single unnamed one."""

    auth = secrets_section("auth")
    if not auth:
        return []

    providers = [None] if auth.get("client_id") else []
    for name, section in auth.items():
        if hasattr(section, "get") and section.get("client_id"):
            providers.append(name)
    return providers


def auth_issuers():
    """The Auth0 tenant URLs that sign-in tokens may come from."""

    auth = secrets_section("auth") or {}
    sections = [auth] + [section for section in auth.values() if hasattr(section, "get")]
    return {issuer_from_metadata_url(section.get("server_metadata_url")) for section in sections} - {""}


def admin_emails():
    """[access].admin_emails: always allowed, always admins, can't be removed in the app."""

    return email_set((secrets_section("access") or {}).get("admin_emails"))


def render_wordmark():
    st.html(
        """
        <div class="bs-nav">
          <div class="bs-word">Construction <span>Talent Discovery</span></div>
        </div>
        """
    )


def gate_page(eyebrow, heading_html, lede):
    """A full page shown instead of the app (sign-in, access denied, setup)."""

    render_wordmark()
    st.html(
        f"""
        <section class="bs-hero">
          <div class="bs-eyebrow">{escape(eyebrow)}</div>
          <h1>{heading_html}</h1>
          <p class="lede">{escape(lede)}</p>
        </section>
        """
    )


def stop_with_footer():
    render_footer()
    st.stop()


def sign_in_page(providers):
    gate_page(
        "Bright Sky Recruiting",
        "Sign in to find the builders behind the <em>projects.</em>",
        "Your searches and saved candidates are kept under your account and only you can "
        "see them. First time here? Choose Sign up on the next page, using the email your "
        "administrator added."
    )
    with st.container(key="find_button", horizontal=True):
        for provider in providers:
            if st.button("Sign in", key=f"login_{provider or 'default'}", type="primary",
                         icon=":material/login:"):
                if provider:
                    st.login(provider)
                else:
                    st.login()
    st.caption(
        "Signing in sets one essential cookie that keeps you signed in for up to 30 days. "
        "No tracking or advertising cookies are used."
    )
    stop_with_footer()


def sign_out_button(label="Sign out and try another account"):
    if st.button(label, icon=":material/logout:", type="primary"):
        st.logout()


def verify_email_page(email):
    gate_page(
        "Almost there",
        "Check your inbox to <em>verify your email.</em>",
        f"We sent a link to {email}. Click it, then sign out and sign in again."
    )
    sign_out_button("Sign out")
    stop_with_footer()


def access_denied_page(email):
    gate_page(
        "Access denied",
        "This account can't use <em>this app.</em>",
        f"{email or 'The account you signed in with'} isn't on the list of recruiters. "
        "Ask your administrator to add you, then sign in again."
    )
    sign_out_button()
    stop_with_footer()


def setup_needed_page():
    gate_page(
        "Setup needed",
        "Sign-in isn't <em>set up yet.</em>",
        "The site administrator needs to add the [auth] and [access] sections to the "
        "deployment's secrets. See the README."
    )
    stop_with_footer()


def require_user():
    """(email, signed_in, is_admin) for the signed-in recruiter. Stops the page otherwise.

    Runs on every rerun, so removing someone, or their admin rights, applies immediately.
    """

    providers = auth_providers()

    if not providers:
        # Local development only: never set DEV_USER_EMAIL on a deployment.
        dev_user = os.getenv("DEV_USER_EMAIL", "").strip().lower()
        if dev_user:
            return dev_user, False, True
        setup_needed_page()

    if not st.user.is_logged_in:
        sign_in_page(providers)

    identity = check_identity(st.user.to_dict(), auth_issuers())

    if not identity.ok:
        logger.warning("Sign-in refused for %s: %s", identity.email or "unknown", identity.reason)
        if identity.needs_verification:
            verify_email_page(identity.email)
        access_denied_page(identity.email)

    email = identity.email
    is_secrets_admin = email in admin_emails()

    try:
        if is_secrets_admin:
            storage.add_recruiter(email, is_admin=True, added_by="secrets")
        recruiter = storage.get_recruiter(email)
        allowed = recruiter is not None and (
            st.session_state.get("bound_identity") == (email, identity.issuer, identity.subject)
            or storage.record_sign_in(email, issuer=identity.issuer, subject=identity.subject)
        )
    except Exception:
        logger.exception("Couldn't check the recruiter list")
        st.error("Couldn't check your account. Refresh the page to try again.")
        st.stop()

    if not allowed:
        logger.warning("Sign-in refused for %s: %s", email,
                       "not on the recruiter list" if recruiter is None
                       else "a different Auth0 account is linked to this email")
        access_denied_page(email)

    st.session_state.bound_identity = (email, identity.issuer, identity.subject)
    return email, True, bool(recruiter["is_admin"]) or is_secrets_admin


user, signed_in, is_admin = require_user()


if st.session_state.get("session_user") != user:
    # New session, or a different user: reopen this user's most recent search.
    st.session_state.session_user = user
    st.session_state.search_id = None
    st.session_state.candidates = []
    st.session_state.excluded = []
    st.session_state.feedback = {}
    st.session_state.feedback_details = {}
    st.session_state.saved_ids = set()
    st.session_state.saved_count = None
    try:
        latest = storage.latest_search(user)
    except Exception:
        latest = None
    if latest:
        st.session_state.search_id = latest["id"]
        st.session_state.candidates = latest["candidates"]
        st.session_state.feedback = storage.feedback_for_search(user, latest["id"])
        st.session_state.feedback_details = storage.feedback_details_for_search(user, latest["id"])
        st.session_state.saved_ids = storage.saved_for_search(user, latest["id"])


# ---------------------------------------------------------------- Recruiters (admin)

@st.dialog("Recruiters", width="large", on_dismiss="rerun")
def manage_recruiters():

    if not is_admin:
        return

    st.caption(
        "People on this list can sign in. After adding someone, send them the site link and "
        "tell them to choose Sign up, using that exact email. Removing someone takes effect "
        "right away; their saved candidates are kept."
    )

    with st.form("add_recruiter", clear_on_submit=True, border=True):
        new_email = st.text_input("Email", placeholder="name@brightskyrecruiting.com")
        new_admin = st.checkbox("Admin: can manage this list")
        if st.form_submit_button("Add recruiter", type="primary", icon=":material/person_add:"):
            email = normalize_email(new_email)
            if "@" not in email or " " in email:
                st.error("Enter a full email address.")
            elif storage.add_recruiter(email, is_admin=new_admin, added_by=user):
                logger.info("%s added recruiter %s (admin=%s)", user, email, new_admin)
                st.success(f"Added {email}.")
            else:
                st.warning(f"{email} is already on the list.")

    locked = admin_emails()

    for row in storage.list_recruiters():
        email = row["email"]
        fixed = email == user or email in locked
        with st.container(border=True, key=f"recruiter_{email}"):
            info, actions = st.columns([3, 2], vertical_alignment="center")
            with info:
                role = "Admin" if row["is_admin"] else "Recruiter"
                if email in locked:
                    role += " (set in secrets)"
                st.markdown(f"**{escape(email)}**  \n{role}")
                seen = row["last_seen_at"]
                st.caption(f"Last signed in {seen:%b %d, %Y}" if seen else "Hasn't signed in yet")
            with actions:
                with st.container(horizontal=True, horizontal_alignment="right"):
                    if st.button("Remove admin" if row["is_admin"] else "Make admin",
                                 key=f"admin_{email}", disabled=fixed):
                        storage.set_admin(email, not row["is_admin"])
                        logger.info("%s set admin=%s for %s", user, not row["is_admin"], email)
                        st.rerun(scope="fragment")
                    if row["subject"] and st.button(
                        "Reset link", key=f"reset_{email}", disabled=email == user,
                        help="Use when their Auth0 account was deleted and created again."
                    ):
                        storage.reset_sign_in(email)
                        logger.info("%s reset the sign-in link for %s", user, email)
                        st.rerun(scope="fragment")
                    if st.button("Remove", key=f"remove_{email}", disabled=fixed,
                                 icon=":material/person_remove:"):
                        storage.remove_recruiter(email)
                        logger.info("%s removed recruiter %s", user, email)
                        st.rerun(scope="fragment")


# ---------------------------------------------------------------- Nav

if st.session_state.saved_count is None:
    try:
        st.session_state.saved_count = storage.saved_count(user)
    except Exception:
        st.session_state.saved_count = 0

saved_count = st.session_state.saved_count

nav_left, nav_right = st.columns([2, 1], vertical_alignment="center")

with nav_left:
    render_wordmark()

with nav_right:
    with st.container(key="nav_saved", horizontal=True, horizontal_alignment="right"):
        if st.button(
            f"Saved ({saved_count})",
            icon=":material/bookmarks:",
            type="secondary"
        ):
            show_saved_candidates()

        with st.popover("Account", icon=":material/account_circle:", help=user):
            if signed_in:
                st.caption("Signed in as")
                st.markdown(f"**{escape(user)}**")
                if is_admin and st.button("Manage recruiters", icon=":material/group:",
                                          width="stretch"):
                    manage_recruiters()
                if st.button("Sign out", icon=":material/logout:", width="stretch"):
                    st.logout()
            else:
                st.caption("Local development: sign-in is off")
                st.markdown(f"**{escape(user)}**")
                if st.button("Manage recruiters", icon=":material/group:", width="stretch"):
                    manage_recruiters()


# ---------------------------------------------------------------- Hero

st.html(
    """
    <section class="bs-hero">
      <div class="bs-eyebrow">Architecture · Engineering · Construction</div>
      <h1>Find the builders behind the <em>projects.</em></h1>
      <p class="lede">Describe a role or drop in a job description. We search public sources for
         people with real project experience, beyond exact job titles, and show the
         evidence behind every match.</p>
    </section>
    """
)


# ---------------------------------------------------------------- Search

with st.container(key="search_panel"):

    st.html('<div class="bs-eyebrow">New search</div>')
    st.subheader("Who are you looking for?")

    role_column, side_column = st.columns([3, 2], gap="large")

    with role_column:
        role_description = st.text_area(
            "Role requirements",
            placeholder=(
                "Example: I need a commercial construction "
                "superintendent in Southern California with "
                "healthcare project experience and subcontractor "
                "coordination experience."
            ),
            height=200
        )

    with side_column:
        uploaded_file = st.file_uploader(
            "Job description (optional)",
            type=SUPPORTED_EXTENSIONS,
            help=(
                "A job description, client requisition, or project brief, "
                "as PDF or Word .docx. Text you type is used too, and takes priority. "
                f"Max {MAX_FILE_BYTES // (1024 * 1024)} MB."
            )
        )

        location = st.text_input(
            "Location",
            placeholder="Example: San Diego, California",
            help="Optional when you upload a document that states the job location."
        )

    if uploaded_file is None:
        st.session_state.document = None
        st.session_state.pop("document_text", None)

    elif (
        st.session_state.document is None
        or st.session_state.document["file_id"] != uploaded_file.file_id
    ):
        try:
            with st.spinner("Reading document..."):
                extracted = extract_document_text(
                    uploaded_file.getvalue(),
                    uploaded_file.name
                )

            st.session_state.document = {
                "file_id": uploaded_file.file_id,
                "name": uploaded_file.name,
                "method": extracted["method"],
                "page_count": extracted["page_count"],
                "truncated": extracted["truncated"]
            }
            st.session_state.document_text = extracted["text"]

        except DocumentError as error:
            st.session_state.document = None
            st.session_state.pop("document_text", None)
            st.error(str(error))

        except Exception:
            st.session_state.document = None
            st.session_state.pop("document_text", None)
            st.error(
                "Something went wrong while reading this document. "
                "Try again, or type the requirements instead."
            )

    document = st.session_state.document

    if document:
        read_with = {
            "gemini": "scanned PDF, read with Gemini",
            "docx": "Word document"
        }.get(document["method"], "text extracted")

        pages = (
            f"{document['page_count']} page(s), "
            if document["page_count"]
            else ""
        )

        st.caption(f":material/description: {document['name']}: {pages}{read_with}.")

        if document["truncated"]:
            st.warning(
                "This document is long, so only the first part will be used. "
                "Trim the text below if important details are missing."
            )

        with st.expander("Review text from document"):
            st.text_area(
                "Text used for the search (edit to remove anything irrelevant)",
                key="document_text",
                height=250
            )

    search_ready = bool(gemini_key())

    if not search_ready:
        st.error(SETUP_MESSAGE, icon=":material/key_off:")

    with st.container(key="find_button"):
        find_clicked = st.button(
            "Find candidates",
            type="primary",
            icon=":material/travel_explore:",
            disabled=not search_ready
        )

    if find_clicked:

        document_text = (
            st.session_state.get("document_text", "")
            if document
            else ""
        )

        search_description = build_role_description(
            role_description,
            document_text,
            document["name"] if document else ""
        )

        if not search_description.strip():
            st.warning(
                "Please describe the role requirements "
                "or upload a job description document."
            )

        elif not location.strip() and not document_text.strip():
            st.warning("Please enter a location.")

        elif unrecognized_city(location):
            st.warning(
                f"We couldn't find the city in \"{location.strip()}\". Check the "
                "spelling and search again, or enter a nearby larger city "
                "(for example, \"San Diego, CA\").",
                icon=":material/wrong_location:"
            )

        else:

            try:

                with st.status("Searching for candidates…", expanded=True) as status:

                    st.write("Reading the role requirements…")
                    role_requirements = analyze_role(
                        search_description,
                        location
                    )

                    if not location.strip():
                        found_location = role_requirements.get("location", "")
                        st.write(
                            f"Location from document: {found_location}"
                            if found_location
                            else "No location found in the document, "
                            "so the search is not limited by location."
                        )

                    st.write("Expanding titles, project types and companies…")
                    search_queries = generate_search_queries(role_requirements)

                    st.write("Searching public sources…")
                    web_results = search_public_web(search_queries)

                    used_fallback = any(
                        result.get("provider") == "ddgs"
                        for result in web_results
                    )
                    if used_fallback:
                        st.write(
                            "Tavily wasn't available, so DuckDuckGo was used instead."
                        )

                    st.write("Pulling out candidates and their evidence…")
                    candidates = extract_candidates(
                        role_requirements,
                        web_results
                    )

                    st.write("Scoring and ranking…")
                    ranking = score_and_rank(candidates, role_requirements)
                    candidates = assign_candidate_ids(
                        ranking.candidates
                    )[:MAX_CANDIDATES]

                    status.update(
                        label=f"Search complete: {len(candidates)} possible candidates",
                        state="complete",
                        expanded=False
                    )

                st.session_state.candidates = candidates
                st.session_state.excluded = ranking.excluded
                st.session_state.feedback = {}
                st.session_state.feedback_details = {}
                st.session_state.saved_ids = set()
                st.session_state.used_fallback = used_fallback

                try:
                    st.session_state.search_id = storage.create_search(
                        user,
                        title=" ".join(
                            str(role_requirements.get(field) or "").strip()
                            for field in ("seniority", "role_family")
                        ).strip(),
                        role_description=search_description,
                        location=location.strip() or str(role_requirements.get("location") or ""),
                        requirements=role_requirements,
                        ranked_candidates=candidates,
                    )
                except Exception:
                    st.session_state.search_id = None
                    st.warning(
                        "Results are shown, but this search couldn't be stored, so "
                        "Save and feedback won't be kept. Try the search again.",
                        icon=":material/cloud_off:"
                    )

            except MissingApiKeyError:

                st.error(SETUP_MESSAGE, icon=":material/key_off:")

            except Exception as error:

                if is_invalid_key_error(error):
                    st.error(
                        "The site's Gemini API key was rejected. The site administrator "
                        f"needs to check {GEMINI_KEY_NAME} in the deployment's secrets.",
                        icon=":material/key_off:"
                    )
                else:
                    st.error("The candidate search failed. Please try again.")

                with st.expander("Technical details"):
                    st.code(str(error))


# ---------------------------------------------------------------- Results

if st.session_state.candidates:

    count = len(st.session_state.candidates)
    st.html(
        f"""
        <div class="bs-results-head">
          <div>
            <div class="bs-eyebrow">Results</div>
            <h2>{count} possible candidate{'s' if count != 1 else ''}</h2>
          </div>
          <span class="bs-muted">Ranked by match score. Check every claim against its source.</span>
        </div>
        """
    )

    if st.session_state.get("used_fallback"):
        st.info(
            "These results come partly or fully from DuckDuckGo, a backup search "
            "used when Tavily isn't set up or fails. It returns short snippets, so "
            "fewer candidates and less evidence may be found.",
            icon=":material/info:"
        )

    excluded = st.session_state.get("excluded") or []
    if excluded:
        with st.expander(
            f"{len(excluded)} hidden by the role's exclusions",
            icon=":material/visibility_off:"
        ):
            render_items(
                [
                    {
                        "name": item.get("name", ""),
                        "detail": " · ".join(
                            part for part in (
                                str(item.get("professional_identity") or ""),
                                str(item.get("reason") or ""),
                            ) if part
                        ),
                    }
                    for item in excluded
                ],
                "unknown", "–", "name", "detail"
            )

    for index, candidate in enumerate(st.session_state.candidates):
        render_candidate(candidate, index, show_buttons=True)


render_footer()
