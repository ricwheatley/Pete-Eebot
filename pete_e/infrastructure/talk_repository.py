"""PostgreSQL conversation history. Never hold a connection across provider I/O."""

from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pete_e.application.exceptions import ConflictError, ForbiddenError, NotFoundError


class TalkRepository:
    def __init__(self, pool, profile_id, user_id):
        self.pool = pool
        self.owner = (profile_id, user_id)

    @contextmanager
    def _session(self, *, write=False):
        with self.pool.connection() as conn, conn.transaction(), conn.cursor(
            row_factory=dict_row
        ) as cur:
            if write:
                cur.execute("SET LOCAL lock_timeout = '4s'")
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"talk:{self.owner[0]}:{self.owner[1]}",),
                )
            else:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute(
                "SELECT FROM user_profiles WHERE id=%s AND is_active", self.owner[:1]
            )
            if cur.fetchone() is None:
                raise ForbiddenError()
            yield cur

    def _settings(self, cur):
        cur.execute(
            "SELECT detail,focus FROM talk_preferences WHERE profile_id=%s AND user_id=%s",
            self.owner,
        )
        return cur.fetchone() or dict(detail=None, focus=None)

    def preference(self, value, *, field="detail"):
        if field not in ("detail", "focus"):
            raise ValueError("Unknown preference")
        # The owner lock serialises independent edits from different devices.
        with self._session(write=True) as cur:
            settings = self._settings(cur)
            settings[field] = value
            if all(v is None for v in settings.values()):
                cur.execute(
                    "DELETE FROM talk_preferences WHERE profile_id=%s AND user_id=%s",
                    self.owner,
                )
            else:
                cur.execute(
                    """INSERT INTO talk_preferences(profile_id,user_id,detail,focus)
                       VALUES (%s,%s,%s,%s) ON CONFLICT(profile_id,user_id)
                       DO UPDATE SET detail=excluded.detail, focus=excluded.focus""",
                    (*self.owner, settings["detail"], settings["focus"]),
                )
            return self._settings(cur)[field]

    def focus(self):
        with self._session() as cur:
            return self._settings(cur)["focus"]

    def _recent(self, cur, thread_id, limit, before=None):
        cur.execute(
            """SELECT position,thread_id,event_id,started_at,question,answer,
                   started_at > clock_timestamp() - interval '3 minutes' AS current
                   FROM talk_turns WHERE profile_id=%s AND user_id=%s AND thread_id=%s
                   AND NOT cleared AND position < %s ORDER BY position DESC LIMIT %s""",
            (*self.owner, thread_id, before or 2147483647, limit),
        )
        return list(reversed(cur.fetchall()))

    def history(self, thread_id=None, before=None):
        with self._session() as cur:
            cur.execute(
                """SELECT thread_id, max(position) AS version, max(started_at) AS latest,
                     max(left(question,64)) FILTER (WHERE position=1) AS title
                     FROM talk_turns WHERE profile_id=%s AND user_id=%s AND NOT cleared
                     GROUP BY thread_id ORDER BY latest DESC""",
                self.owner,
            )
            threads = cur.fetchall()
            if not thread_id and threads:
                thread_id = threads[0]["thread_id"]
            version = next(
                (row["version"] for row in threads if row["thread_id"] == thread_id),
                None,
            )
            if thread_id and not version:
                raise NotFoundError("Conversation unavailable.")
            return dict(
                threads=threads,
                thread_id=thread_id,
                version=version or 0,
                **self._settings(cur),
                turns=self._recent(cur, thread_id, 40, before) if thread_id else [],
            )

    def _event(self, cur, event_id):
        cur.execute(
            """SELECT thread_id,position,event_id,request_hash,answer,cleared,
                    started_at > clock_timestamp() - interval '3 minutes' AS current
                    FROM talk_turns WHERE profile_id=%s AND user_id=%s AND event_id=%s""",
            (*self.owner, event_id),
        )
        return cur.fetchone()

    def event(self, event_id):
        with self._session() as cur:
            row = self._event(cur, event_id)
            if not row or row["cleared"]:
                raise NotFoundError("No matching message.")
            return row

    def _check_version(self, cur, thread_id, version):
        cur.execute(
            """SELECT position,cleared,answer IS NULL AND
                    started_at > clock_timestamp() - interval '3 minutes' AS busy
                    FROM talk_turns WHERE profile_id=%s AND user_id=%s AND thread_id=%s
                    ORDER BY position DESC LIMIT 1""",
            (*self.owner, thread_id),
        )
        row = cur.fetchone()
        if (row and (row["cleared"] or row["busy"])) or (
            row["position"] if row else 0
        ) != version:
            raise ConflictError(
                "This conversation changed or is still processing. Reload the conversation."
            )

    def begin(self, command, digest, question):
        with self._session(write=True) as cur:
            existing = self._event(cur, command.event_id)
            if existing:
                if existing["request_hash"] != digest or existing["cleared"]:
                    raise ConflictError("Message ID already used.")
                return existing, [], None
            self._check_version(cur, command.thread_id, command.version)
            recent = self._recent(cur, command.thread_id, 6)
            cur.execute(
                """INSERT INTO talk_turns
                        (profile_id,user_id,thread_id,position,event_id,request_hash,question)
                        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (
                    *self.owner,
                    command.thread_id,
                    command.version + 1,
                    command.event_id,
                    digest,
                    question,
                ),
            )
            return None, recent, self._settings(cur)["detail"]

    def finish(self, event_id, answer):
        with self._session(write=True) as cur:
            cur.execute(
                """UPDATE talk_turns SET answer=%s WHERE profile_id=%s AND user_id=%s
                        AND event_id=%s AND answer IS NULL AND NOT cleared""",
                (Jsonb(answer), *self.owner, event_id),
            )
            row = self._event(cur, event_id)
            if not row or row["cleared"] or not row["answer"]:
                raise ConflictError(
                    "Conversation unavailable. Check Food before logging again."
                )
            return row

    def clear(self, thread_id, version):
        with self._session(write=True) as cur:
            self._check_version(cur, thread_id, version)
            cur.execute(
                """UPDATE talk_turns SET cleared=true,question=NULL,answer=NULL,request_hash=NULL
                      WHERE profile_id=%s AND user_id=%s AND thread_id=%s AND NOT cleared""",
                (*self.owner, thread_id),
            )
            if cur.rowcount != version:
                raise ConflictError("Conversation changed. Reload the conversation.")
