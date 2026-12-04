# Construction Talent Discovery

An AI-assisted research tool that helps recruiters find construction professionals by searching
public sources for evidence of actual project experience, not only exact job titles.

Built in collaboration with **Bright Sky Recruiting**.

> **Status:** working prototype (Streamlit). A production front end is being designed. See
> [DESIGN.md](DESIGN.md).

---

## Why this exists

Construction candidates often don't carry the job title a recruiter searches for. A strong
superintendent may be listed as a "General Foreman" or "Field Operations Manager", and may show up
only on a general contractor's project page or in a press release about a ground-up build. This
tool:

- Takes a recruiter's requirements in plain language, from an uploaded **job description (PDF or Word .docx)**, or both
- Expands the search to alternative and adjacent titles, project types, skills and companies
- Searches the public web for people with matching project experience
- Splits what it finds into **verified facts**, **reasonable inferences** and **unknowns**
- Links every claim to the source it came from
- Ranks candidates with a score the recruiter can see broken down
- Records recruiter feedback (Save / Relevant / Not relevant)

It is a **research assistant, not a decision maker**. Every result is something for the recruiter
to check.

## How it works

```
Recruiter input (typed role description and/or job PDF/DOCX + location)
        │
        ▼
0. extract_document_text    services/document_service.py  PDF via pypdf (Gemini fallback for scans), DOCX via python-docx
1. analyze_role             services/gemini_service.py    Gemini turns free text into structured requirements
2. generate_search_queries  services/gemini_service.py    Builds people-finding queries: LinkedIn profiles, project news, team pages, press
3. search_public_web        services/search_service.py    Runs up to 30 Tavily searches in parallel (DuckDuckGo fallback), drops job postings, dedupes and merges
4. extract_candidates       services/candidate_service.py Gemini pulls candidates and sorts their claims into facts, inferences and unknowns
5. rank_candidates          services/ranking_service.py   Scores each candidate out of 100 by fixed rules
        │
        ▼
Results UI (app.py)
```

### Match score (0–100)

| Component            | Max |
| -------------------- | --: |
| Role match           |  25 |
| Required experience  |  35 |
| Project type         |  20 |
| Location             |  10 |
| Public evidence      |  10 |

## Tech stack

| Layer           | Tool                                                           |
| --------------- | -------------------------------------------------------------- |
| UI (current)    | [Streamlit](https://streamlit.io)                              |
| LLM             | Google Gemini via `google-genai` (model set by `GEMINI_MODEL`) |
| Web search      | [Tavily](https://tavily.com), with [ddgs](https://pypi.org/project/ddgs/) (DuckDuckGo) as a keyless fallback |
| Storage         | SQLAlchemy: [Supabase](https://supabase.com) Postgres when deployed, SQLite locally |
| Language        | Python 3.11+                                                   |

## Getting started

### Prerequisites

- Python 3.11 or newer
- A Gemini API key: [Google AI Studio](https://aistudio.google.com/apikey)
- A Tavily API key: [tavily.com](https://tavily.com) (optional but recommended; see below)

### Setup

```bash
git clone https://github.com/AnaMkerval/ConstructionTalentDiscoveryProject.git
cd ConstructionTalentDiscoveryProject

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then fill in your keys
```

### Environment variables

| Variable         | Required | Description                                               |
| ---------------- | :------: | --------------------------------------------------------- |
| `GEMINI_API_KEY` |   yes    | Google Gemini API key (company-owned on the deployed site, see below) |
| `TAVILY_API_KEY` |    no    | Tavily search API key. Recommended: without it, or when a Tavily call fails, the app falls back to DuckDuckGo |
| `GEMINI_MODEL`   |    no    | Gemini model override (default `gemini-3.5-flash-lite`)   |
| `GEMINI_FALLBACK_MODELS` | no | Comma-separated models to try when the main one is overloaded (default `gemini-3.1-flash-lite,gemini-3.5-flash`) |
| `DATABASE_URL`   |    no    | Postgres connection string (Supabase on the deployed site). Unset: a local SQLite file in `data/` |
| `DEV_USER_EMAIL` |    no    | Local development only, until sign-in is added: the user whose saved candidates are loaded |

The DuckDuckGo fallback (`ddgs`) needs no key, but it is unofficial, rate-limited and returns
only short snippets, so it usually finds fewer candidates. The results page says when it was used.
Gemini is still required: the fallback covers web search only.

Never commit `.env` or `.streamlit/secrets.toml`. Both are in `.gitignore`.

### API keys on the deployed site

The site runs on keys from **Gemini and Tavily accounts that Bright Sky owns**, not on any team
member's personal key. Usage and billing sit with the company, and the site keeps working after
the team hands it over. Recruiters never see or enter keys.

Set the keys as deployment secrets, never in code. On Streamlit Community Cloud, add them under
*App settings → Secrets* as top-level entries:

```toml
GEMINI_API_KEY = "..."
TAVILY_API_KEY = "..."
```

On other hosts, set them as environment variables. Locally, put your own test keys in `.env`.

If `GEMINI_API_KEY` is missing, the page says search isn't set up and the search button is
disabled. If the key is rejected, the error tells the recruiter to contact the site
administrator. Without `TAVILY_API_KEY`, web search uses DuckDuckGo. Key lookup is in
`services/api_keys.py`.

### Saved candidates and the database

Each finished search, its candidates and the recruiter's Save / Relevant / Not relevant clicks
are stored, so saved candidates survive a refresh, a new tab, a server restart and new
searches. The **Saved** button lists everything a recruiter saved across all their searches,
and opening the app reopens their most recent search.

- **Locally**, nothing to set up: the app creates `data/talent_discovery.db` (SQLite, gitignored).
  Set `DEV_USER_EMAIL` in `.env` so your saves persist across refreshes.
- **Deployed**, set `DATABASE_URL` to a Supabase Postgres connection string as a secret, next to the
  API keys:
  1. Create a Supabase project (Bright Sky's account). Free projects pause after about a week
     with no activity.
  2. *Project Settings → Database → Connection string*: copy the **Session pooler** URI (works
     over IPv4) and fill in the database password.
  3. Add it as `DATABASE_URL = "postgresql://..."` in the deployment's secrets.

  The app creates its tables (`searches`, `candidates`, `feedback`) on first start and turns on
  row-level security with no policies, so Supabase's public API keys can't read them. Only the
  server connects, with the connection string. It never reaches the browser.

**Sign-in is not added yet** (issue #8, next PR). Until then, without `DEV_USER_EMAIL` each
browser session is its own anonymous user, so visitors never see each other's saves, but saves
don't survive a refresh.

**Deleting candidate data:** `Storage().delete_candidate(candidate_id)` erases one person from
every search and shortlist (for deletion requests), and `Storage().delete_searches_before(cutoff)`
erases old searches (for a retention policy). Both are in `services/storage.py`.

### Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests use a temporary SQLite database. To run them against Postgres, set `TEST_DATABASE_URL`
to an **empty test database**: the tests drop the app's tables first.

### Run

```bash
streamlit run app.py
```

Then open http://localhost:8501.

## Project structure

```
.
├── app.py                       # Streamlit UI and pipeline orchestration
├── services/
│   ├── api_keys.py              # Reads the company's Gemini/Tavily keys from the deployment
│   ├── document_service.py      # Job description extraction (PDF, DOCX)
│   ├── gemini_service.py        # Role analysis and search-query generation
│   ├── search_service.py        # Parallel Tavily search (ddgs fallback), URL cleanup, merging
│   ├── candidate_service.py     # Candidate extraction (facts / inferences / unknowns)
│   ├── candidate_identity.py    # Stable candidate IDs across searches
│   ├── ranking_service.py       # Fixed-rule scoring and score explanations
│   └── storage.py               # Searches, candidates and feedback (Supabase Postgres or SQLite)
├── tests/                       # pytest suite
├── requirements.txt
├── requirements-dev.txt
├── DESIGN.md                    # Front-end and architecture design (in progress)
└── README.md
```

## Responsible use

This tool collects information about real people from public sources.

- Use results only to find candidates and decide whom to contact, never as the only basis for a
  hiring decision.
- Check every inference with the candidate before relying on it.
- Don't store or export candidate data beyond what the recruiting workflow needs.
- Follow the terms of service of the sources that are searched.

## Team

| Name | GitHub | Role |
| ---- | ------ | ---- |
| AnaMkerval | [@AnaMkerval](https://github.com/AnaMkerval) | Worked on the demo version (role analysis, search and ranking), DuckDuckGo search fallback |
| _TODO_ | [@Zzznrz](https://github.com/Zzznrz) | Candidate search pipeline and ranking improvements |
| _TODO_ | [@jakerecharte](https://github.com/jakerecharte) | Front-end design and build, front-end to back-end integration |

**Partner:** Bright Sky Recruiting (domain expertise, requirements, recruiter feedback)

## Contributing

1. Create a branch from `main` (`yourname/short-description`).
2. Keep secrets out of commits.
3. Open a pull request and ask at least one teammate to review it.

## License

_TODO: choose a license with the team and Bright Sky Recruiting, or mark the repo proprietary._
