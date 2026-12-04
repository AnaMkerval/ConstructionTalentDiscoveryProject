"""Saved searches, candidates and recruiter feedback.

Uses Postgres (Supabase in production) when DATABASE_URL is set, and a local
SQLite file otherwise. The connection runs only on the server: the browser
never talks to the database.

Every method that reads or writes a recruiter's data takes their email as a
required argument and filters by it. Nothing here takes a user ID from the
browser; the app passes the signed-in user.
"""

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    select,
    text,
)


load_dotenv()


DATABASE_URL_NAME = "DATABASE_URL"
DEFAULT_SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "talent_discovery.db"

DECISIONS = ("saved", "relevant", "not_relevant")


metadata = MetaData()

searches = Table(
    "searches",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("user_email", String(320), nullable=False, index=True),
    Column("title", Text, nullable=False, default=""),
    Column("role_description", Text, nullable=False, default=""),
    Column("location", Text, nullable=False, default=""),
    Column("requirements_json", Text, nullable=False, default="{}"),
    Column("status", String(20), nullable=False, default="complete"),
    Column("candidate_count", Integer, nullable=False, default=0),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

candidates = Table(
    "candidates",
    metadata,
    Column("search_id", String(36), ForeignKey("searches.id", ondelete="CASCADE"), primary_key=True),
    Column("id", String(32), primary_key=True),
    Column("rank", Integer, nullable=False),
    Column("name", Text, nullable=False, default=""),
    Column("professional_identity", Text, nullable=False, default=""),
    Column("location", Text, nullable=False, default=""),
    Column("match_score", Integer, nullable=False, default=0),
    Column("payload_json", Text, nullable=False),
)

feedback = Table(
    "feedback",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_email", String(320), nullable=False, index=True),
    Column("search_id", String(36), ForeignKey("searches.id", ondelete="CASCADE"), nullable=False),
    Column("candidate_id", String(32), nullable=False, index=True),
    Column("decision", String(20), nullable=False),
    Column("reason", Text),
    Column("note", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("user_email", "candidate_id", "search_id", name="uq_feedback_user_candidate_search"),
)


users = Table(
    "users",
    metadata,
    Column("email", String(320), primary_key=True),
    Column("issuer", Text, nullable=False),
    Column("subject", String(255), nullable=False),
    Column("first_seen_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
)


def database_url() -> str:
    return os.getenv(DATABASE_URL_NAME, "").strip() or f"sqlite:///{DEFAULT_SQLITE_PATH}"


def _sqlalchemy_url(url: str) -> str:
    """Supabase gives postgres:// or postgresql:// URLs; use the psycopg 3 driver."""

    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user(user_email) -> str:
    email = str(user_email or "").strip().lower()
    if not email:
        raise ValueError("A signed-in user is required.")
    return email


def _clip(value, limit=500) -> str:
    return str(value or "")[:limit]


class Storage:

    def __init__(self, url: str | None = None):

        url = _sqlalchemy_url(url or database_url())

        if url.startswith("sqlite:///"):
            path = url.removeprefix("sqlite:///")
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.engine = create_engine(url)
        else:
            # prepare_threshold=None keeps psycopg working behind Supabase's
            # transaction pooler, which doesn't support prepared statements.
            self.engine = create_engine(
                url,
                pool_pre_ping=True,
                connect_args={"prepare_threshold": None},
            )

        metadata.create_all(self.engine)

        if self.engine.dialect.name == "postgresql":
            # No policies: Supabase's anon/authenticated API keys get no access.
            # The server connects as the database owner, which RLS doesn't restrict.
            with self.engine.begin() as connection:
                for table in metadata.sorted_tables:
                    connection.execute(text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))

    # ------------------------------------------------------------ users

    def record_sign_in(self, user_email, *, issuer: str, subject: str) -> bool:
        """Link an email to the provider account that first signed in with it.

        Returns False if a different account (issuer + subject) now presents
        the same email, for example an account that was deleted and recreated.
        An administrator can allow it with forget_user().
        """

        user = _user(user_email)
        if not issuer or not subject:
            raise ValueError("issuer and subject are required.")

        now = _now()

        with self.engine.begin() as connection:
            row = connection.execute(
                select(users.c.issuer, users.c.subject).where(users.c.email == user)
            ).first()

            if row is None:
                connection.execute(users.insert().values(
                    email=user, issuer=issuer, subject=subject,
                    first_seen_at=now, last_seen_at=now,
                ))
                return True

            if (row.issuer, row.subject) != (issuer, subject):
                return False

            connection.execute(
                users.update().where(users.c.email == user).values(last_seen_at=now)
            )
            return True

    def forget_user(self, user_email) -> None:
        """Unlink an email from its provider account (admin), keeping their data."""

        with self.engine.begin() as connection:
            connection.execute(delete(users).where(users.c.email == _user(user_email)))

    # ------------------------------------------------------------ searches

    def create_search(
        self,
        user_email,
        *,
        title: str = "",
        role_description: str,
        location: str,
        requirements: dict,
        ranked_candidates: list[dict],
    ) -> str:
        """Store a finished search and its candidates. Candidates need an "id"."""

        user = _user(user_email)
        search_id = str(uuid.uuid4())

        with self.engine.begin() as connection:
            connection.execute(searches.insert().values(
                id=search_id,
                user_email=user,
                title=_clip(title, 200),
                role_description=role_description or "",
                location=location or "",
                requirements_json=json.dumps(requirements or {}, default=str),
                status="complete",
                candidate_count=len(ranked_candidates),
                created_at=_now(),
            ))

            rows = [
                {
                    "search_id": search_id,
                    "id": candidate["id"],
                    "rank": rank,
                    "name": _clip(candidate.get("name")),
                    "professional_identity": _clip(candidate.get("professional_identity")),
                    "location": _clip(candidate.get("location")),
                    "match_score": int(candidate.get("match_score") or 0),
                    "payload_json": json.dumps(candidate, default=str),
                }
                for rank, candidate in enumerate(ranked_candidates)
            ]
            if rows:
                connection.execute(candidates.insert(), rows)

        return search_id

    def latest_search(self, user_email) -> dict | None:
        """The user's most recent search with its ranked candidates, or None."""

        user = _user(user_email)

        with self.engine.connect() as connection:
            search = connection.execute(
                select(searches)
                .where(searches.c.user_email == user)
                .order_by(searches.c.created_at.desc())
                .limit(1)
            ).mappings().first()

            if search is None:
                return None

            payloads = connection.execute(
                select(candidates.c.payload_json)
                .where(candidates.c.search_id == search["id"])
                .order_by(candidates.c.rank)
            ).scalars().all()

        return {
            "id": search["id"],
            "title": search["title"],
            "role_description": search["role_description"],
            "location": search["location"],
            "created_at": search["created_at"],
            "candidates": [json.loads(payload) for payload in payloads],
        }

    # ------------------------------------------------------------ feedback

    def feedback_for_search(self, user_email, search_id) -> dict[str, str]:
        """{candidate_id: decision} for one of the user's searches."""

        user = _user(user_email)

        with self.engine.connect() as connection:
            rows = connection.execute(
                select(feedback.c.candidate_id, feedback.c.decision)
                .where(feedback.c.user_email == user)
                .where(feedback.c.search_id == search_id)
            ).all()

        return {candidate_id: decision for candidate_id, decision in rows}

    def set_feedback(
        self,
        user_email,
        search_id,
        candidate_id,
        decision: str,
        reason: str | None = None,
        note: str | None = None,
    ) -> None:
        """Record a decision. Clicking again replaces the earlier one."""

        user = _user(user_email)

        if decision not in DECISIONS:
            raise ValueError(f"Unknown decision: {decision!r}")

        with self.engine.begin() as connection:
            self._require_own_candidate(connection, user, search_id, candidate_id)

            now = _now()
            values = {
                "user_email": user,
                "search_id": search_id,
                "candidate_id": candidate_id,
                "decision": decision,
                "reason": reason,
                "note": note,
                "created_at": now,
                "updated_at": now,
            }

            if self.engine.dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert

            statement = insert(feedback).values(**values)
            connection.execute(statement.on_conflict_do_update(
                index_elements=["user_email", "candidate_id", "search_id"],
                set_={
                    "decision": statement.excluded.decision,
                    "reason": statement.excluded.reason,
                    "note": statement.excluded.note,
                    "updated_at": statement.excluded.updated_at,
                },
            ))

    def clear_feedback(self, user_email, search_id, candidate_id) -> None:

        user = _user(user_email)

        with self.engine.begin() as connection:
            connection.execute(
                delete(feedback)
                .where(feedback.c.user_email == user)
                .where(feedback.c.search_id == search_id)
                .where(feedback.c.candidate_id == candidate_id)
            )

    def _require_own_candidate(self, connection, user, search_id, candidate_id) -> None:

        found = connection.execute(
            select(candidates.c.id)
            .join(searches, searches.c.id == candidates.c.search_id)
            .where(searches.c.user_email == user)
            .where(candidates.c.search_id == search_id)
            .where(candidates.c.id == candidate_id)
        ).first()

        if found is None:
            raise LookupError("No such candidate in this user's searches.")

    # ------------------------------------------------------------ shortlist

    def saved_count(self, user_email) -> int:

        user = _user(user_email)

        with self.engine.connect() as connection:
            return connection.execute(
                select(func.count(func.distinct(feedback.c.candidate_id)))
                .where(feedback.c.user_email == user)
                .where(feedback.c.decision == "saved")
            ).scalar_one()

    def saved_candidates(self, user_email) -> list[dict]:
        """One entry per saved person, most recently saved first.

        Each entry: {"candidate": latest stored payload,
                     "saved_from": [{"search_id", "title", "role_description",
                                     "location", "searched_at", "saved_at"}]}
        """

        user = _user(user_email)

        with self.engine.connect() as connection:
            rows = connection.execute(
                select(
                    feedback.c.candidate_id,
                    feedback.c.updated_at,
                    candidates.c.payload_json,
                    searches.c.id.label("search_id"),
                    searches.c.title,
                    searches.c.role_description,
                    searches.c.location,
                    searches.c.created_at,
                )
                .join(candidates, (candidates.c.search_id == feedback.c.search_id)
                      & (candidates.c.id == feedback.c.candidate_id))
                .join(searches, searches.c.id == feedback.c.search_id)
                .where(feedback.c.user_email == user)
                .where(searches.c.user_email == user)
                .where(feedback.c.decision == "saved")
                .order_by(feedback.c.updated_at.desc())
            ).mappings().all()

        by_candidate: dict[str, dict] = {}

        for row in rows:
            entry = by_candidate.get(row["candidate_id"])
            if entry is None:
                entry = by_candidate[row["candidate_id"]] = {
                    "candidate": json.loads(row["payload_json"]),
                    "saved_from": [],
                }
            entry["saved_from"].append({
                "search_id": row["search_id"],
                "title": row["title"],
                "role_description": row["role_description"],
                "location": row["location"],
                "searched_at": row["created_at"],
                "saved_at": row["updated_at"],
            })

        return list(by_candidate.values())

    def unsave(self, user_email, candidate_id) -> None:
        """Remove a person from the user's shortlist in every search."""

        user = _user(user_email)

        with self.engine.begin() as connection:
            connection.execute(
                delete(feedback)
                .where(feedback.c.user_email == user)
                .where(feedback.c.candidate_id == candidate_id)
                .where(feedback.c.decision == "saved")
            )

    # ------------------------------------------------------------ data deletion (admin)

    def delete_candidate(self, candidate_id) -> int:
        """Erase everything stored about one person, for every user.

        For deletion requests. Returns the number of candidate rows removed.
        """

        with self.engine.begin() as connection:
            connection.execute(delete(feedback).where(feedback.c.candidate_id == candidate_id))
            result = connection.execute(delete(candidates).where(candidates.c.id == candidate_id))

        return result.rowcount

    def delete_searches_before(self, cutoff: datetime) -> int:
        """Erase searches older than cutoff, with their candidates and feedback.

        For a retention policy. Returns the number of searches removed.
        """

        with self.engine.begin() as connection:
            old = select(searches.c.id).where(searches.c.created_at < cutoff)
            connection.execute(delete(feedback).where(feedback.c.search_id.in_(old)))
            connection.execute(delete(candidates).where(candidates.c.search_id.in_(old)))
            result = connection.execute(delete(searches).where(searches.c.created_at < cutoff))

        return result.rowcount
