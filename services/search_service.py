import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit, urlunsplit

import streamlit as st
from ddgs import DDGS
from ddgs.exceptions import DDGSException
from dotenv import load_dotenv
from tavily import TavilyClient

from services.api_keys import tavily_key


load_dotenv()


# Where to look for each kind of query. "include_domains" limits a search to
# those sites. LinkedIn profiles (linkedin.com/in) name real people with
# their title and employer, so they are the most reliable source of leads.
LINKEDIN_PROFILES = ["linkedin.com/in"]

CATEGORY_SETTINGS = {
    "title_queries": {
        "search_depth": "basic",
        "max_results": 6,
        "priority": 1,
        "include_domains": LINKEDIN_PROFILES
    },
    "project_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 2
    },
    "skill_queries": {
        "search_depth": "basic",
        "max_results": 5,
        "priority": 3,
        "include_domains": LINKEDIN_PROFILES
    },
    "company_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 4
    },
    "broader_queries": {
        "search_depth": "basic",
        "max_results": 5,
        "priority": 5,
        "include_domains": LINKEDIN_PROFILES
    },
    "evidence_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 6
    }
}


# Job boards and staffing sites. Their pages describe open positions, not
# people, so they never yield candidates. Excluded from every search.
JOB_SITE_DOMAINS = [
    "indeed.com",
    "ziprecruiter.com",
    "glassdoor.com",
    "simplyhired.com",
    "careerbuilder.com",
    "monster.com",
    "jobleads.com",
    "vaia.com",
    "hiringcafe.com",
    "diversityjobs.com",
    "ihireengineering.com",
    "ihireconstruction.com",
    "jobsinconstruction.com",
    "constructionjobs.com",
    "trabajo.org",
    "gem.com",
    "michaelpage.com",
    "roberthalf.com",
    "lensa.com",
    "talent.com",
    "jooble.org",
    "salary.com",
    "builtin.com",
    "dice.com",
    "snagajob.com",
    "k2staffinginc.com",
    "amundsongroup.com",
    "thebirmgroup.com"
]

# Link paths and page titles that mark a job ad, salary page or careers page.
JOB_PATH_PATTERN = re.compile(
    r"/(jobs?|careers?|job-details?|job-listings?|open-positions?|openings|"
    r"apply|vacanc(y|ies)|employment|hiring|recruit\w*)(/|-|\.|$)"
    r"|/q-|/apply-|/open-position",
    re.IGNORECASE
)
JOB_HOST_PATTERN = re.compile(r"^(jobs|careers|apply|hire)\.", re.IGNORECASE)
JOB_TITLE_PATTERN = re.compile(
    r"\b(jobs|hiring|job opening|now hiring|apply now|open roles?|salary|"
    r"salaries|careers|vacanc(y|ies))\b",
    re.IGNORECASE
)


def is_job_posting(url: str, title: str = "") -> bool:
    """True for job ads, job boards, salary and careers pages."""

    parts = urlsplit(str(url).strip())
    host = parts.netloc.lower().removeprefix("www.")

    if any(
        host == domain or host.endswith("." + domain)
        for domain in JOB_SITE_DOMAINS
    ):
        return True

    if JOB_HOST_PATTERN.search(host):
        return True

    if JOB_PATH_PATTERN.search(parts.path):
        return True

    return bool(JOB_TITLE_PATTERN.search(str(title or "")))


CATEGORY_ORDER = [
    "title_queries",
    "project_queries",
    "skill_queries",
    "company_queries",
    "broader_queries",
    "evidence_queries"
]


CATEGORY_QUERY_LIMITS = {
    "title_queries": 8,
    "project_queries": 5,
    "skill_queries": 5,
    "company_queries": 3,
    "broader_queries": 4,
    "evidence_queries": 5
}


MAX_SEARCH_TASKS = 30


DDGS_MAX_WORKERS = 2
DDGS_ATTEMPTS = 2

# ddgs rate-limits bursts, so cap how many run at once, whether ddgs is the
# only provider or a fallback after Tavily errors.
DDGS_SLOTS = threading.BoundedSemaphore(DDGS_MAX_WORKERS)


def safe_score(value) -> float:
    """Return a numeric search score, or zero for malformed values."""

    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def clean_url(url: str) -> str:
    """Remove query parameters and fragments for duplicate detection."""

    parts = urlsplit(
        str(url).strip()
    )

    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            "",
            ""
        )
    )


def get_settings(category: str) -> dict:
    return CATEGORY_SETTINGS.get(
        category,
        {
            "search_depth": "basic",
            "max_results": 5,
            "priority": 99
        }
    )


def build_tasks(search_queries: dict) -> list[tuple[str, str]]:
    """Convert query categories into unique search tasks."""

    if not isinstance(search_queries, dict):
        return []

    tasks = []
    seen_queries = set()

    for category in CATEGORY_ORDER:

        queries = search_queries.get(
            category,
            []
        )

        if isinstance(queries, str):
            queries = [queries]

        if not isinstance(queries, list):
            continue

        category_limit = CATEGORY_QUERY_LIMITS.get(category, 0)
        category_count = 0

        for query in queries:

            if len(tasks) >= MAX_SEARCH_TASKS:
                return tasks

            if category_count >= category_limit:
                break

            query = " ".join(
                str(query).split()
            ).strip()

            if not query:
                continue

            query_key = query.lower()

            if query_key in seen_queries:
                continue

            seen_queries.add(
                query_key
            )

            tasks.append(
                (
                    category,
                    query
                )
            )

            category_count += 1

    return tasks


def build_result(
    category: str,
    query: str,
    title,
    url,
    content,
    score,
    provider: str
) -> dict:

    return {
        "query": query,
        "category": category,
        "title": title or "Untitled result",
        "url": url,
        "content": str(content or "No preview available."),
        "score": safe_score(score),
        "provider": provider
    }


def search_with_tavily(
    category: str,
    query: str,
    api_key: str
) -> list[dict]:

    settings = get_settings(category)

    client = TavilyClient(
        api_key=api_key
    )

    search_options = {
        "query": query,
        "search_depth": settings["search_depth"],
        "max_results": settings["max_results"],
        "include_answer": False
    }

    if settings.get("include_domains"):
        search_options["include_domains"] = settings["include_domains"]
    else:
        search_options["exclude_domains"] = JOB_SITE_DOMAINS

    response = client.search(**search_options)

    if not isinstance(response, dict):
        raise ValueError("Tavily returned an invalid response.")

    raw_results = response.get("results", [])

    if not isinstance(raw_results, list):
        raise ValueError("Tavily returned invalid results data.")

    results = []

    for item in raw_results:

        if not isinstance(item, dict) or not item.get("url"):
            continue

        if is_job_posting(item.get("url"), item.get("title")):
            continue

        results.append(
            build_result(
                category,
                query,
                item.get("title"),
                item.get("url"),
                item.get("content"),
                item.get("score", 0),
                "tavily"
            )
        )

    return results


def ddgs_query(query: str, settings: dict) -> str:
    """ddgs has no domain filter parameter, so use the site: operator."""

    domains = settings.get("include_domains") or []

    if domains:
        return f"site:{domains[0]} {query}"

    return query


def search_with_ddgs(
    category: str,
    query: str
) -> list[dict]:
    """Keyless DuckDuckGo search. Fallback only: unofficial and rate-limited."""

    settings = get_settings(category)

    raw_results = []

    # ddgs often says "No results found" when a backend is briefly blocked,
    # so retry once before treating the query as empty.
    for attempt in range(DDGS_ATTEMPTS):
        try:
            with DDGS_SLOTS:
                raw_results = DDGS().text(
                    ddgs_query(query, settings),
                    max_results=settings["max_results"]
                ) or []
            break
        except DDGSException as error:
            if attempt == DDGS_ATTEMPTS - 1:
                if "no results" in str(error).lower():
                    return []
                raise
            time.sleep(1)

    raw_results = [
        item
        for item in raw_results
        if isinstance(item, dict)
        and item.get("href")
        and not is_job_posting(item.get("href"), item.get("title"))
    ]

    # ddgs returns no relevance score, so derive one from result position
    # (1.0 for the first hit, falling toward 0) to keep Tavily's 0-1 scale.
    count = len(raw_results)

    return [
        build_result(
            category,
            query,
            item.get("title"),
            item.get("href"),
            item.get("body"),
            1 - position / count,
            "ddgs"
        )
        for position, item in enumerate(raw_results)
    ]


def search_one_query(
    category: str,
    query: str,
    api_key: str = ""
) -> list[dict]:
    """Search with Tavily when a key is set, falling back to ddgs."""

    if api_key:
        try:
            return search_with_tavily(category, query, api_key)
        except Exception as error:
            print(
                f"Tavily search failed, falling back to ddgs "
                f"({category}: {query}): {error}"
            )

    return search_with_ddgs(category, query)


def merge_results(
    results: list[dict]
) -> list[dict]:
    """Merge duplicate pages and preserve their search sources."""

    merged = {}

    for result in results:

        if not isinstance(result, dict):
            continue

        normalized_url = clean_url(
            result.get(
                "url",
                ""
            )
        )

        if not normalized_url:
            continue

        if normalized_url not in merged:

            merged[normalized_url] = {
                **result,
                "queries": [
                    result.get(
                        "query",
                        ""
                    )
                ],
                "categories": [
                    result.get(
                        "category",
                        ""
                    )
                ]
            }

            continue

        existing = merged[
            normalized_url
        ]

        query = result.get(
            "query",
            ""
        )

        category = result.get(
            "category",
            ""
        )

        if query not in existing["queries"]:
            existing["queries"].append(
                query
            )

        if category not in existing["categories"]:
            existing["categories"].append(
                category
            )

        result_score = safe_score(result.get("score", 0))
        existing_score = safe_score(existing.get("score", 0))

        if result_score > existing_score:
            existing["score"] = result_score

        result_content = str(result.get("content", "") or "")
        existing_content = str(existing.get("content", "") or "")

        if len(result_content) > len(existing_content):
            existing["content"] = result_content

    return list(
        merged.values()
    )


@st.cache_data(
    ttl=3600,
    show_spinner=False
)
def search_public_web(
    search_queries: dict
) -> list[dict]:

    api_key = tavily_key()

    tasks = build_tasks(
        search_queries
    )

    if not tasks:
        return []

    all_results = []
    failed_queries = []

    # Tavily handles 10 at once easily. ddgs calls are capped separately
    # (DDGS_SLOTS) because DuckDuckGo blocks bursts.
    with ThreadPoolExecutor(
        max_workers=10
    ) as executor:

        future_tasks = {
            executor.submit(
                search_one_query,
                category,
                query,
                api_key
            ): (
                category,
                query
            )
            for category, query in tasks
        }

        for future in as_completed(
            future_tasks
        ):

            category, query = future_tasks[
                future
            ]

            try:

                all_results.extend(
                    future.result()
                )

            except Exception as error:

                failed_queries.append(
                    {
                        "category": category,
                        "query": query,
                        "error": str(error)
                    }
                )

    if failed_queries and not all_results:
        print(
            f"{len(failed_queries)} search queries failed."
        )

        failed_summary = "; ".join(
            f"{item['category']}: {item['error']}"
            for item in failed_queries[:3]
        )
        raise RuntimeError(
            f"{len(failed_queries)} web searches failed. "
            f"Details: {failed_summary}"
        )

    if failed_queries:
        # Some searches still worked, so keep their results instead of
        # failing the whole search.
        print(
            f"{len(failed_queries)} of {len(tasks)} web searches failed. "
            f"Results may be incomplete."
        )

    merged_results = merge_results(
        all_results
    )

    merged_results.sort(
        key=lambda result: (
            get_settings(
                result.get(
                    "category",
                    ""
                )
            )["priority"],
            -safe_score(result.get("score", 0))
        )
    )

    return merged_results
