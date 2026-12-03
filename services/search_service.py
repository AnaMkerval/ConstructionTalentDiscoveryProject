import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit, urlunsplit

import streamlit as st
from dotenv import load_dotenv
from tavily import TavilyClient


load_dotenv()


CATEGORY_SETTINGS = {
    "title_queries": {
        "search_depth": "basic",
        "max_results": 5,
        "priority": 1
    },
    "project_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 2
    },
    "skill_queries": {
        "search_depth": "basic",
        "max_results": 5,
        "priority": 3
    },
    "company_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 4
    },
    "broader_queries": {
        "search_depth": "basic",
        "max_results": 5,
        "priority": 5
    },
    "evidence_queries": {
        "search_depth": "advanced",
        "max_results": 5,
        "priority": 6
    }
}


CATEGORY_ORDER = [
    "title_queries",
    "project_queries",
    "skill_queries",
    "company_queries",
    "broader_queries",
    "evidence_queries"
]


CATEGORY_QUERY_LIMITS = {
    "title_queries": 6,
    "project_queries": 6,
    "skill_queries": 6,
    "company_queries": 4,
    "broader_queries": 3,
    "evidence_queries": 5
}


MAX_SEARCH_TASKS = 30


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


def search_one_query(
    category: str,
    query: str
) -> list[dict]:

    api_key = os.getenv(
        "TAVILY_API_KEY"
    )

    if not api_key:
        raise ValueError(
            "TAVILY_API_KEY was not found."
        )

    settings = get_settings(
        category
    )

    client = TavilyClient(
        api_key=api_key
    )

    response = client.search(
        query=query,
        search_depth=settings["search_depth"],
        max_results=settings["max_results"],
        include_answer=False
    )

    if not isinstance(response, dict):
        raise ValueError("Tavily returned an invalid response.")

    results = []

    raw_results = response.get("results", [])

    if not isinstance(raw_results, list):
        raise ValueError("Tavily returned invalid results data.")

    for item in raw_results:

        if not isinstance(item, dict):
            continue

        url = item.get(
            "url",
            ""
        )

        if not url:
            continue

        results.append(
            {
                "query": query,
                "category": category,
                "title": item.get(
                    "title",
                    "Untitled result"
                ),
                "url": url,
                "content": str(
                    item.get(
                        "content",
                        "No preview available."
                    ) or "No preview available."
                ),
                "score": safe_score(item.get("score", 0))
            }
        )

    return results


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

    tasks = build_tasks(
        search_queries
    )

    if not tasks:
        return []

    all_results = []
    failed_queries = []

    with ThreadPoolExecutor(
        max_workers=5
    ) as executor:

        future_tasks = {
            executor.submit(
                search_one_query,
                category,
                query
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
        failed_summary = "; ".join(
            f"{item['category']}: {item['error']}"
            for item in failed_queries[:3]
        )
        raise RuntimeError(
            f"{len(failed_queries)} web searches failed. "
            f"Results may be incomplete. Details: {failed_summary}"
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
