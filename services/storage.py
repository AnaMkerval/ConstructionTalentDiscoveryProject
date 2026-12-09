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
    Boolean,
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


# Who may use the app. issuer + subject are the Auth0 account that first signed
# in with the email; NULL until then. (The older "users" table is no longer used.)
recruiters = Table(
    "recruiters",
    metadata,
    Column("email", String(320), primary_key=True),
    Column("is_admin", Boolean, nullable=False, default=False),
    Column("added_by", String(320), nullable=False, default=""),
    Column("added_at", DateTime(timezone=True), nullable=False),
    Column("issuer", Text),
    Column("subject", String(255)),
    Column("last_seen_at", DateTime(timezone=True)),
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

    # ------------------------------------------------------------ recruiters

    def get_recruiter(self, user_email) -> dict | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                select(recruiters).where(recruiters.c.email == _user(user_email))
            ).mappings().first()
        return dict(row) if row else None

    def list_recruiters(self) -> list[dict]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(recruiters).order_by(recruiters.c.is_admin.desc(), recruiters.c.email)
            ).mappings().all()
        return [dict(row) for row in rows]

    def add_recruiter(self, user_email, *, is_admin: bool = False, added_by: str = "") -> bool:
        """Allow an email to use the app. False if it's already on the list."""

        user = _user(user_email)
        if "@" not in user:
            raise ValueError("An email address is required.")

        with self.engine.begin() as connection:
            exists = connection.execute(
                select(recruiters.c.email).where(recruiters.c.email == user)
            ).first()
            if exists:
                return False
            connection.execute(recruiters.insert().values(
                email=user, is_admin=bool(is_admin), added_by=_clip(added_by, 320),
                added_at=_now(),
            ))
            return True

    def set_admin(self, user_email, is_admin: bool) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                recruiters.update()
                .where(recruiters.c.email == _user(user_email))
                .values(is_admin=bool(is_admin))
            )

    def remove_recruiter(self, user_email) -> None:
        """Take away access. Their searches and saved candidates are kept."""

        with self.engine.begin() as connection:
            connection.execute(delete(recruiters).where(recruiters.c.email == _user(user_email)))

    def record_sign_in(self, user_email, *, issuer: str, subject: str) -> bool:
        """Link a recruiter's email to the Auth0 account that first signs in with it.

        Returns False if the email isn't on the list, or if a different account
        (issuer + subject) now presents it, for example one deleted and created
        again in Auth0. An admin can allow that with reset_sign_in().
        """

        user = _user(user_email)
        if not issuer or not subject:
            raise ValueError("issuer and subject are required.")

        with self.engine.begin() as connection:
            row = connection.execute(
                select(recruiters.c.issuer, recruiters.c.subject).where(recruiters.c.email == user)
            ).first()

            if row is None:
                return False

            if row.subject is not None and (row.issuer, row.subject) != (issuer, subject):
                return False

            connection.execute(
                recruiters.update().where(recruiters.c.email == user)
                .values(issuer=issuer, subject=subject, last_seen_at=_now())
            )
            return True

    def reset_sign_in(self, user_email) -> None:
        """Unlink an email from its Auth0 account; the next account to sign in with it is linked."""

        with self.engine.begin() as connection:
            connection.execute(
                recruiters.update().where(recruiters.c.email == _user(user_email))
                .values(issuer=None, subject=None)
            )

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
