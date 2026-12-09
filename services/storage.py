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

# A recruiter's rating of a candidate in a search. Saving is separate (the
# saves table), so a candidate can be saved and rated at once.
DECISIONS = ("relevant", "not_relevant")

# Why a recruiter marked a candidate Not relevant: stored code -> label.
NOT_RELEVANT_REASONS = {
    "wrong_role": "Wrong role or level",
    "wrong_location": "Wrong location",
    "not_enough_experience": "Not enough experience",
    "wrong_project_types": "Wrong project types",
    "outdated_info": "Outdated or wrong info",
    "duplicate": "Duplicate",
    "other": "Other",
}

NOTE_MAX_LENGTH = 1000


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

# The recruiter's shortlist: one row per candidate saved from a search.
saves = Table(
    "saves",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_email", String(320), nullable=False, index=True),
    Column("search_id", String(36), ForeignKey("searches.id", ondelete="CASCADE"), nullable=False),
    Column("candidate_id", String(32), nullable=False, index=True),
    Column("saved_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("user_email", "candidate_id", "search_id", name="uq_saves_user_candidate_search"),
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
        self._move_saves_out_of_feedback()

        if self.engine.dialect.name == "postgresql":
            # No policies: Supabase's anon/authenticated API keys get no access.
            # The server connects as the database owner, which RLS doesn't restrict.
            with self.engine.begin() as connection:
                for table in metadata.sorted_tables:
                    connection.execute(text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))

    def _move_saves_out_of_feedback(self) -> None:
        """Saves used to be a feedback decision; move any such rows to the saves table.

        A moved row becomes a save with no rating. Safe to run at every start.
        """

        with self.engine.begin() as connection:
            old = connection.execute(
                select(feedback.c.user_email, feedback.c.search_id,
                       feedback.c.candidate_id, feedback.c.updated_at)
                .where(feedback.c.decision == "saved")
            ).mappings().all()
            if not old:
                return

            already = set(connection.execute(
                select(saves.c.user_email, saves.c.search_id, saves.c.candidate_id)
            ).all())
            rows = [
                {"user_email": row["user_email"], "search_id": row["search_id"],
                 "candidate_id": row["candidate_id"], "saved_at": row["updated_at"]}
                for row in old
                if (row["user_email"], row["search_id"], row["candidate_id"]) not in already
            ]
            if rows:
                connection.execute(saves.insert(), rows)
            connection.execute(delete(feedback).where(feedback.c.decision == "saved"))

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

    def feedback_details_for_search(self, user_email, search_id) -> dict[str, dict]:
        """{candidate_id: {"reason", "note"}} for ratings in one of the user's searches
        that have a reason or a note."""

        user = _user(user_email)

        with self.engine.connect() as connection:
            rows = connection.execute(
                select(feedback.c.candidate_id, feedback.c.reason, feedback.c.note)
                .where(feedback.c.user_email == user)
                .where(feedback.c.search_id == search_id)
                .where(feedback.c.reason.is_not(None) | feedback.c.note.is_not(None))
            ).all()

        return {cid: {"reason": reason, "note": note} for cid, reason, note in rows}

    def set_feedback(
        self,
        user_email,
        search_id,
        candidate_id,
        decision: str,
        reason: str | None = None,
        note: str | None = None,
    ) -> None:
        """Rate a candidate. Rating again replaces the earlier rating, reason and note.

        A reason and a note can only go with not_relevant. Saving is separate.
        """

        user = _user(user_email)

        if decision not in DECISIONS:
            raise ValueError(f"Unknown decision: {decision!r}")
        note = str(note).strip()[:NOTE_MAX_LENGTH] if note is not None else ""
        note = note or None
        if (reason is not None or note is not None) and decision != "not_relevant":
            raise ValueError("Only a Not relevant decision takes a reason or note")
        if reason is not None and reason not in NOT_RELEVANT_REASONS:
            raise ValueError(f"Unknown reason: {reason!r}")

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
        """Remove the user's rating of a candidate in a search. Saves are kept."""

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

    def saved_for_search(self, user_email, search_id) -> set[str]:
        """IDs of the candidates the user saved from one of their searches."""

        user = _user(user_email)

        with self.engine.connect() as connection:
            rows = connection.execute(
                select(saves.c.candidate_id)
                .where(saves.c.user_email == user)
                .where(saves.c.search_id == search_id)
            ).scalars().all()

        return set(rows)

    def save(self, user_email, search_id, candidate_id) -> None:
        """Add a candidate to the user's shortlist. Saving twice is harmless."""

        user = _user(user_email)

        with self.engine.begin() as connection:
            self._require_own_candidate(connection, user, search_id, candidate_id)

            if self.engine.dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert

            connection.execute(
                insert(saves)
                .values(user_email=user, search_id=search_id,
                        candidate_id=candidate_id, saved_at=_now())
                .on_conflict_do_nothing(index_elements=["user_email", "candidate_id", "search_id"])
            )

    def unsave_from_search(self, user_email, search_id, candidate_id) -> None:
        """Undo saving a candidate from one search. Ratings are kept."""

        user = _user(user_email)

        with self.engine.begin() as connection:
            connection.execute(
                delete(saves)
                .where(saves.c.user_email == user)
                .where(saves.c.search_id == search_id)
                .where(saves.c.candidate_id == candidate_id)
            )

    def saved_count(self, user_email) -> int:

        user = _user(user_email)

        with self.engine.connect() as connection:
            return connection.execute(
                select(func.count(func.distinct(saves.c.candidate_id)))
                .where(saves.c.user_email == user)
            ).scalar_one()

    def saved_by_search(self, user_email) -> list[dict]:
        """The user's saved candidates, filed under the search each was saved for.

        Searches come most recently saved-to first; within a search, candidates
        come most recently saved first. A person saved for two searches is
        listed under both.

        Each entry: {"search": {"search_id", "title", "role_description",
                                "location", "searched_at"},
                     "candidates": [{"candidate": stored payload, "saved_at"}]}
        """

        user = _user(user_email)

        with self.engine.connect() as connection:
            rows = connection.execute(
                select(
                    saves.c.candidate_id,
                    saves.c.saved_at,
                    candidates.c.payload_json,
                    searches.c.id.label("search_id"),
                    searches.c.title,
                    searches.c.role_description,
                    searches.c.location,
                    searches.c.created_at,
                )
                .join(candidates, (candidates.c.search_id == saves.c.search_id)
                      & (candidates.c.id == saves.c.candidate_id))
                .join(searches, searches.c.id == saves.c.search_id)
                .where(saves.c.user_email == user)
                .where(searches.c.user_email == user)
                .order_by(saves.c.saved_at.desc(), saves.c.candidate_id)
            ).mappings().all()

        by_search: dict[str, dict] = {}

        for row in rows:
            group = by_search.get(row["search_id"])
            if group is None:
                group = by_search[row["search_id"]] = {
                    "search": {
                        "search_id": row["search_id"],
                        "title": row["title"],
                        "role_description": row["role_description"],
                        "location": row["location"],
                        "searched_at": row["created_at"],
                    },
                    "candidates": [],
                }
            group["candidates"].append({
                "candidate": json.loads(row["payload_json"]),
                "saved_at": row["saved_at"],
            })

        return list(by_search.values())

    def unsave(self, user_email, candidate_id) -> None:
        """Remove a person from the user's shortlist in every search. Ratings are kept."""

        user = _user(user_email)

        with self.engine.begin() as connection:
            connection.execute(
                delete(saves)
                .where(saves.c.user_email == user)
                .where(saves.c.candidate_id == candidate_id)
            )

    # ------------------------------------------------------------ data deletion (admin)

    def delete_candidate(self, candidate_id) -> int:
        """Erase everything stored about one person, for every user.

        For deletion requests. Returns the number of candidate rows removed.
        """

        with self.engine.begin() as connection:
            connection.execute(delete(feedback).where(feedback.c.candidate_id == candidate_id))
            connection.execute(delete(saves).where(saves.c.candidate_id == candidate_id))
            result = connection.execute(delete(candidates).where(candidates.c.id == candidate_id))

        return result.rowcount

    def delete_searches_before(self, cutoff: datetime) -> int:
        """Erase searches older than cutoff, with their candidates and feedback.

        For a retention policy. Returns the number of searches removed.
        """

        with self.engine.begin() as connection:
            old = select(searches.c.id).where(searches.c.created_at < cutoff)
            connection.execute(delete(feedback).where(feedback.c.search_id.in_(old)))
            connection.execute(delete(saves).where(saves.c.search_id.in_(old)))
            connection.execute(delete(candidates).where(candidates.c.search_id.in_(old)))
            result = connection.execute(delete(searches).where(searches.c.created_at < cutoff))

        return result.rowcount
