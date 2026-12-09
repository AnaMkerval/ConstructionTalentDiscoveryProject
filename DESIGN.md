# Design: Construction Talent Discovery

**Owner (front end and integration):** @jakerecharte
**Partner:** Bright Sky Recruiting
**Status:** Draft. Sections marked **OPEN** need a team decision.
**Last updated:** 2026-12-03

---

## 1. Purpose

Construction talent is hard to find by job title. One person might be a "Superintendent" at a
general contractor, a "General Foreman" at a subcontractor, and a "Field Operations Manager" at an
owner's rep firm, and do almost the same job in each. The best evidence of what someone can do is
usually the **projects they have built**: a GC's project page, a press release about a
groundbreaking, a trade publication article, or an industry award. Their résumé is often harder to
find.

This tool helps Bright Sky recruiters find construction professionals through that project
evidence, and shows clearly how strong the evidence is for each candidate.

## 2. Goals

1. Get a recruiter from a role request (for example, "a commercial superintendent in San Diego who
   has run ground-up tilt-up projects") to a short list of candidates backed by evidence.
2. Make project evidence the center of the UI: what is **verified**, what is **inferred**, and
   what is **still unknown** about a candidate's project history.
3. Keep recruiter feedback so ranking improves for the roles and markets Bright Sky actually
   fills.

### Non-goals (for now)

- Contacting candidates or running outreach from the tool
- Integrating with an ATS (applicant tracking system)
- Automated hiring decisions

## 3. Construction domain

The UI and data model should use the language construction recruiters use.

| Concept | Examples | Where it shows up |
| ------- | -------- | ----------------- |
| **Role family** | Superintendent, Project Manager, Project Engineer, Estimator, Preconstruction Manager, Safety Manager, MEP Coordinator, Foreman / General Foreman, Scheduler | Search input, candidate header, filters |
| **Alternative and adjacent titles** | Superintendent ↔ General Foreman ↔ Field Operations Manager; PM ↔ Project Executive ↔ Construction Manager | Search preview ("We'll also search for…") |
| **Project type / market sector** | Commercial, multifamily, industrial / warehouse, data center, education, public works, wet utilities, heavy civil, tenant improvement, mission critical | Filters, project tags |
| **Construction method / scope** | Ground-up, tilt-up, concrete, steel, wood frame, TI / renovation, design-build | Project details |
| **Company type** | General contractor, specialty / trade subcontractor, owner's rep / CM, developer | Candidate employer and filters |
| **Credentials** | OSHA 30, PMP, LEED AP, CHST / CSP, state contractor license, DBIA | Requirements chips, "verify" prompts |
| **Evidence sources** | GC and sub project pages, press releases, trade publications, award listings, public bid / permit records, professional profiles | Source links on every claim |

The role-analysis step already extracts most of these (`role_family`, `alternative_titles`,
`adjacent_titles`, `project_types`, `company_types`, `certifications`, `evidence_sources` in
`services/gemini_service.py`). The front end should show them, not hide them.

**OPEN:** Ask Bright Sky which role families and markets matter most. Those become the default
filters and the test cases.

## 4. Users and key workflows

| User | Workflow |
| ---- | -------- |
| Recruiter | Describe the role, review and adjust the parsed requirements, run the search, scan ranked candidates, check project evidence, save or dismiss |
| Recruiter | Return to saved candidates and past searches for a req |
| Bright Sky lead | Review shortlists and judge result quality across roles and markets |

**OPEN:** How many recruiters? Are searches organized by client or req? Are shortlists shared?

## 5. Current architecture (prototype)

```
Streamlit (app.py)  ──calls──▶  services/*  ──▶  Gemini, Tavily (ddgs / DuckDuckGo fallback)
     │
     └─ st.session_state (candidates, feedback): lost on refresh
```

Limits found in the prototype:

| # | Issue | Where | Impact |
| - | ----- | ----- | ------ |
| 1 | Pipeline orchestration lives in the UI file | `app.py` | No other front end can call it |
| 2 | Back end imports Streamlit (`@st.cache_data`) | `services/search_service.py` | Services can't run outside Streamlit |
| 3 | Feedback exists only in session state | `app.py` | Lost on refresh, never reaches ranking |
| 4 | Candidate ID is `name + index` | `app.py` `candidate_key` | Not stable across searches |
| 5 | One blocking call with a spinner | `app.py` | Searches take a long time (up to 30 web searches plus several LLM calls) with no progress shown |
| 6 | Raw exceptions shown to users | `app.py` | Confusing, and may leak internals |
| 7 | Candidate data is a loose `dict` | `services/candidate_service.py` | No contract between front end and back end |
| 8 | ~~Project-type synonyms are hardcoded for one sector only~~ Fixed in #15: sector synonyms are in `services/ranking_config.py` | `services/ranking_service.py` | Ranking favors that one market sector over every other project type |

## 6. Front-end options

### Option A: Polish Streamlit

Theme it, split it into pages, show pipeline steps with `st.status`, and add SQLite for feedback.

- **Pros:** fastest path, all Python, one deploy
- **Cons:** limited layout (no list next to an evidence panel, weak filtering), reruns the whole
  page on every click, and looks like a prototype to a client

### Option B: FastAPI back end + React (Vite + TypeScript) front end. **Recommended**

Wrap the existing services in a small API and build a dedicated recruiter UI.

- **Pros:** full control over the results and evidence experience, live progress, a typed contract
  from Pydantic to TypeScript, and front end and back end can be worked on in parallel
- **Cons:** two deployables, plus CORS and auth to handle, and the most initial work

### Option C: FastAPI + server-rendered HTML (Jinja + HTMX)

- **Pros:** one Python deploy, much better UX than Streamlit, light JavaScript
- **Cons:** harder to build rich interactions such as filtering and keyboard triage

**OPEN:** Pick an option. The rest of this doc assumes **B**. Sections 7 and 8 apply to C almost
unchanged.

## 7. Back-end integration plan

### 7.1 Refactor (needed for every option)

1. Add `services/pipeline.py` with
   `run_search(role_description, location, on_progress=None) -> SearchResult`, moving the five
   steps out of `app.py`.
2. Replace `@st.cache_data` in `search_service.py` with a framework-agnostic cache.
3. Add Pydantic models in `services/models.py`: `RoleRequirements`, `Candidate`, `ProjectEvidence`,
   `Fact`, `Inference`, `ScoreExplanation`, `SearchResult`.
4. Give each candidate a stable ID, such as a hash of the normalized name, employer and primary
   source URL.
5. ~~Move the project-type synonyms in `ranking_service.py` into a config covering every market
   sector Bright Sky recruits for.~~ Done in #15 (`services/ranking_config.py`); confirm the
   sectors with Bright Sky (section 12, question 1).

### 7.2 API (draft)

| Method | Path | Purpose |
| ------ | ---- | ------- |
| `POST` | `/api/documents/extract` | Multipart PDF or DOCX upload. Returns `{text, method, page_count, truncated}` for the recruiter to review |
| `POST` | `/api/searches/parse` | Parse the role description into requirements without searching, so the recruiter can review them first |
| `POST` | `/api/searches` | Start a search with the reviewed requirements and get back `{search_id}` |
| `GET`  | `/api/searches/{id}/events` | SSE stream of stages: `analyzing role`, `building queries`, `searching sources (n/30)`, `extracting candidates`, `ranking`, `done` |
| `GET`  | `/api/searches/{id}` | Requirements, queries and ranked candidates |
| `GET`  | `/api/searches` | Search history |
| `POST` | `/api/candidates/{id}/feedback` | `{search_id, decision: saved \| relevant \| not_relevant, reason?, note?}` |
| `GET`  | `/api/shortlist` | Saved candidates |

Long-running work runs as a background task. Starting with FastAPI `BackgroundTasks` is enough.

### 7.3 Data model (draft)

- `searches`: id, role_description, location, requirements_json, created_at, status
- `candidates`: id, search_id, name, current_title, current_employer, company_type, location,
  match_score, payload_json
- `projects` (later): candidate_id, project_name, market_sector, scope, role_on_project, employer,
  year, source_url
- `feedback`: candidate_id, search_id, decision, reason, note, created_at

Start with SQLite, then Postgres when deployed. **OPEN:** retention period for candidate data.

> A dedicated `projects` table needs the extraction prompt to return structured project entries.
> Today projects appear inside facts and inferences as free text. This is a back-end change to
> agree on with the pipeline owners.

## 8. Front-end design

### 8.1 Screens

1. **New search:** role description, a **job document upload** (PDF or Word .docx), or both, plus location
   (optional when the document states it). Then a **requirements review** step showing the
   parsed role family, alternative titles, project types, company types and credentials as
   editable chips. Recruiters catch misreads here before spending searches.
2. **Search in progress:** a live stage tracker, with the titles and project types being searched
   so the recruiter can see the search reaching beyond exact titles.
3. **Results:** ranked list on the left and candidate evidence on the right.
   - Filters: role family, market sector, company type (GC / sub / owner's rep), location,
     credentials mentioned, score, evidence strength
   - Keyboard triage: `s` save, `r` relevant, `x` not relevant
4. **Shortlist:** saved candidates grouped by search or req, exportable to CSV.
5. **History:** past searches that can be re-opened.

### 8.2 Job document upload (PDF and DOCX)

Recruiters often already have the role in writing, such as a client's job description,
requisition or project brief. They can drop that PDF or Word file in instead of retyping it, or alongside typed
notes ("focus on candidates with tilt-up experience").

**How it works** (`services/document_service.py`, approach adapted from GradeFlow's document
parsing):

1. Validate: `.pdf` or `.docx` only, at most 10 MB, at most 30 PDF pages read, not password
   protected. Legacy `.doc` files get a "save as .docx or PDF" message.
2. Extract text locally. For PDF, read the text layer with `pypdf`. This is fast, free and deterministic.
   For DOCX, read paragraphs and tables in document order with `python-docx`. Tables matter
   because job descriptions often list requirements in them. DOCX always stores real text, so it
   needs no Gemini fallback.
3. For PDF: if that yields almost no text (a scanned PDF), send the PDF to Gemini, which reads it and
   returns only the hiring-relevant text (title, sectors, scope, experience, credentials,
   location) and leaves out EEO and benefits boilerplate.
4. Show the extracted text in an editable panel so the recruiter can trim it.
5. Combine typed notes (which take priority) and document text into one role description, then
   pass it to the existing `analyze_role`. If no location was typed, the location is taken from
   the document.

**UI:** a drop zone under the role description, a file chip showing the name, page count and
whether it was text or scanned, and a collapsible "Review text from PDF" panel. When the PDF is
long, warn that only the first part is used.

**Later:** several documents per search, and showing which
requirements came from the document in the requirements review step.

**Prototype status:** implemented in the Streamlit app.

### 8.3 Candidate card and evidence panel

- **Header:** name, current title, employer and company type, location
- **Match score** with a bar for each of the six components: role match 25, required experience
  30, skills and certifications 10, project type 15, location 10, public evidence 10. Components
  that don't apply show N/A and the total is rescaled to 100
- **Project history:** each project the candidate is linked to, with sector, scope, their role and
  a source link. This is the main evidence a construction recruiter scans for.
- **Evidence sections**, visually distinct, each claim with a source link:
  - Verified: shown in a solid style, quoting the source (for example, "Named as superintendent on
    the 220,000 sq ft tilt-up distribution center in the GC's project page")
  - Inferred: shown in a muted or dashed style, with the reasoning (for example, "Likely held OSHA
    30, given the safety-lead role on a public works job")
  - Unknown: listed as questions for the recruiter's first call (for example, union status,
    current availability, license status)
- **"Recruiter should verify":** concerns, shown as warnings
- **Feedback reason** on "Not relevant" (wrong trade, wrong market, too junior, wrong location,
  not a real person / bad match) to improve ranking later

### 8.4 Stack (Option B)

Vite + React + TypeScript, TanStack Query for server state, Tailwind and a small component library
such as shadcn/ui, and types generated from FastAPI's OpenAPI schema with `openapi-typescript`.

**OPEN:** Does Bright Sky have brand colors, a logo or fonts?

### 8.5 States to design

Empty, document unreadable / scanned / too large / unsupported type, requirements review, search in progress, partial failure (some sources failed), no
candidates found (suggest broadening titles or region), API key missing or quota exhausted, and
network error.

## 9. Non-functional requirements

- **Access:** internal to Bright Sky, not public. **OPEN:** shared password, magic link, or SSO.
- **Cost:** each search uses up to 30 Tavily calls and several Gemini calls. Show usage, and rate
  limit by user.
- **Search fallback:** if `TAVILY_API_KEY` is missing or a Tavily call fails, each query falls
  back to `ddgs` (DuckDuckGo, no key). It is unofficial, rate-limited and returns short snippets,
  so it's a backup only. Each result records its `provider` (`tavily` or `ddgs`) and the UI says
  when the fallback was used. If some searches fail, the rest are still used. Gemini has no
  fallback, so the app still needs a Gemini key.
- **API keys:** decided: the site uses keys from Gemini and Tavily accounts that Bright Sky owns,
  set as deployment secrets. No team member's personal key is tied to the site, and recruiters
  never enter keys. `services/api_keys.py` reads them from the environment (Streamlit exposes
  root-level secrets as environment variables). Without a Gemini key the page shows a setup
  message and disables search. **OPEN:** Bright Sky to create the accounts (both have free tiers)
  and decide on a spending limit.
- **Search strategy:** searches look for people, not job ads. Title, skill and adjacent-title
  queries run on public LinkedIn profiles (`include_domains=["linkedin.com/in"]`; `site:` for
  DuckDuckGo), which name a real person with title, employer and location. Project, company and
  evidence queries run on the open web for project news, team pages, promotions and awards. Job
  boards and staffing sites are excluded, and any page whose link or title looks like a job ad,
  careers or salary page is dropped (`search_service.is_job_posting`). Profile searches get the
  biggest share of the 40 pages Gemini reads (`candidate_service.SOURCES_PER_CATEGORY`), and up
  to 12 candidates are returned. Before this, nearly every result was a job posting and searches
  returned 0 candidates. **OPEN:** confirm with Bright Sky that using public LinkedIn profile
  snippets from a search engine is acceptable to them.
- **Gemini reliability and speed:** the main model is often overloaded (503, or answers after
  15-20s+). Each call retries once, then tries `GEMINI_FALLBACK_MODELS` in order; 404 (retired
  model) also moves on. If a call hasn't answered in 8s, a backup request goes to the next model
  and the first answer wins. A model that failed or was slow is skipped for 5 minutes. Calls time
  out after 30s. Bad-key and bad-request errors fail at once.
- **Search speed:** candidate extraction runs as 4 parallel Gemini calls on batches of sources
  (one long call took 20-45s), and web searches run 10 at a time. A search went from about 67s
  to about 20-30s with Tavily.
- **Privacy:** data about real people is collected, so set a retention policy and offer
  delete-on-request (CCPA applies to California residents).
- **Accessibility:** WCAG AA contrast, keyboard navigation, and no information conveyed by color
  alone (verified, inferred and unknown also differ in icon and label).
- **Field-friendly:** usable on a laptop in a site trailer and readable on a tablet.

## 10. Deployment (**OPEN**)

| Option | Back end | Front end |
| ------ | -------- | --------- |
| Simple | Render / Railway / Fly.io | Same service serves the built static files |
| Split  | Render / Railway | Vercel / Netlify |

## 11. Milestones

| # | Milestone | Owner |
| - | --------- | ----- |
| 1 | Pipeline refactor, Pydantic models, sector config (7.1) | TBD |
| 2 | FastAPI endpoints, SSE progress, SQLite | @jakerecharte |
| 3 | UI: new search, requirements review, progress and results | @jakerecharte |
| 4 | Feedback persistence (with reasons) and shortlist | @jakerecharte |
| 5 | Structured project history in extraction and UI | TBD + @jakerecharte |
| 6 | Auth, deployment, and a pilot with Bright Sky recruiters | TBD |
| 7 | Use feedback to tune ranking per role family and market | TBD |

## 12. Open questions for Bright Sky

1. Which role families and market sectors do you fill most often?
2. Do you recruit mostly for GCs, subcontractors, or both? Does union vs. non-union matter?
3. Which credentials are deal-breakers versus nice to have (OSHA 30, PMP, state license)?
4. What does a strong candidate look like? Could you label results from 10–20 recent searches so
   we can test quality?
5. How many recruiters will use the tool, and do you share shortlists by client or req?
6. Do you have brand guidelines?
7. Do you need export to an ATS or spreadsheet?
8. How long may candidate data be kept?
9. Can Bright Sky create Gemini and Tavily accounts for the site's API keys, and what monthly
   spending limit should we set?
