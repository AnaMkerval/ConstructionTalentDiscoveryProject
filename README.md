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
2. generate_search_queries  services/gemini_service.py    Builds title, project, skill, company, broader and evidence queries
3. search_public_web        services/search_service.py    Runs up to 30 Tavily searches in parallel, then dedupes and merges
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
| Web search      | [Tavily](https://tavily.com)                                   |
| Language        | Python 3.11+                                                   |

## Getting started

### Prerequisites

- Python 3.11 or newer
- A Gemini API key: [Google AI Studio](https://aistudio.google.com/apikey)
- A Tavily API key: [tavily.com](https://tavily.com)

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
| `GEMINI_API_KEY` |   yes    | Google Gemini API key                                     |
| `TAVILY_API_KEY` |   yes    | Tavily search API key                                     |
| `GEMINI_MODEL`   |    no    | Gemini model override (default `gemini-3.5-flash-lite`)   |

Never commit `.env` or `.streamlit/secrets.toml`. Both are in `.gitignore`.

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
│   ├── document_service.py      # Job description extraction (PDF, DOCX)
│   ├── gemini_service.py        # Role analysis and search-query generation
│   ├── search_service.py        # Parallel Tavily search, URL cleanup, merging
│   ├── candidate_service.py     # Candidate extraction (facts / inferences / unknowns)
│   └── ranking_service.py       # Fixed-rule scoring and score explanations
├── requirements.txt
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
| _TODO_ | [@AnaMkerval](https://github.com/AnaMkerval) | Project setup, role analysis, construction search strategy, ranking, deployment prep |
| _TODO_ | [@Zzznrz](https://github.com/Zzznrz) | Candidate search pipeline and ranking improvements |
| _TODO_ | [@jakerecharte](https://github.com/jakerecharte) | Front-end design and build, front-end to back-end integration |

**Partner:** Bright Sky Recruiting (domain expertise, requirements, recruiter feedback)

## Contributing

1. Create a branch from `main` (`yourname/short-description`).
2. Keep secrets out of commits.
3. Open a pull request and ask at least one teammate to review it.

## License

_TODO: choose a license with the team and Bright Sky Recruiting, or mark the repo proprietary._
