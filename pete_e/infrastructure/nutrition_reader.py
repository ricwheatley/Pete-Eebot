"""One revocable profile pairing with explicit, separately authorised writes."""

from uuid import UUID, uuid4

from psycopg.rows import dict_row

from pete_e.application.exceptions import ConflictError
from pete_e.config import settings
from pete_e.infrastructure import postgres_dal


def managed_by_environment() -> bool:
    # Partial environment configuration must never fall back to a browser pairing.
    return (
        settings.PETEEEBOT_NUTRITION_KEY_SHA256 is not None
        or settings.PETEEEBOT_NUTRITION_PROFILE_ID is not None
        or settings.PETEEEBOT_NUTRITION_WRITES
    )


# Loss of owner authority or deactivation suspends access on the next request.
_ENABLED = """
    p.is_active AND u.is_active AND EXISTS (
        SELECT 1 FROM auth_user_roles r
        WHERE r.user_id = u.id AND r.role_name = 'owner'
    )
"""
_FROM = """
    FROM nutrition_reader n
    JOIN user_profiles p ON p.id = n.profile_id
    JOIN auth_users u ON u.id = n.granted_by
"""


def resolve_reader() -> tuple[int, str, str, bool] | None:
    if managed_by_environment():
        return None
    with postgres_dal.get_pool().connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""SELECT n.profile_id, n.key_sha256, n.pairing_id, n.writes_enabled_at
                    {_FROM} WHERE {_ENABLED}"""
            )
            row = cur.fetchone()
    if not row:
        return None
    return row["profile_id"], row["key_sha256"], str(row["pairing_id"]), row["writes_enabled_at"] is not None


def overview() -> dict:
    with postgres_dal.get_pool().connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""SELECT n.pairing_id, n.granted_at, n.granted_by, n.writes_enabled_at,
                           p.display_name, p.slug, p.timezone,
                           ({_ENABLED}) AS enabled {_FROM}"""
            )
            pairing = cur.fetchone()
            cur.execute(
                """SELECT id, slug, display_name, timezone FROM user_profiles
                   WHERE is_active ORDER BY display_name, id"""
            )
            profiles = cur.fetchall()
    return {"pairing": pairing, "profiles": profiles, "managed": managed_by_environment()}


def pair(*, owner_id: int, profile_id: int, digest: str) -> None:
    if managed_by_environment():
        raise ConflictError("Nutrition credentials are managed on the server.")
    with postgres_dal.get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO nutrition_reader (pairing_id, profile_id, key_sha256, granted_by)
                SELECT %s, p.id, %s, u.id FROM user_profiles p, auth_users u
                JOIN auth_user_roles r ON r.user_id = u.id AND r.role_name = 'owner'
                WHERE p.id = %s AND p.is_active AND u.id = %s AND u.is_active
                ON CONFLICT DO NOTHING RETURNING profile_id
                """,
                (uuid4(), digest, profile_id, owner_id),
            )
            if not cur.fetchone():
                raise ConflictError("Check the active profile and owner, or revoke the existing pairing first.")


def revoke(pairing_id: UUID) -> None:
    with postgres_dal.get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM nutrition_reader WHERE pairing_id = %s RETURNING profile_id", (pairing_id,))
            if not cur.fetchone():
                raise ConflictError("The pairing changed. Refresh before revoking access.")


def set_write_access(*, pairing_id: UUID, owner_id: int, enable: bool) -> None:
    """Rotate the revision on every transition to reject stale forms and preflights."""
    if enable and managed_by_environment():
        raise ConflictError("Nutrition credentials are managed on the server.")
    with postgres_dal.get_pool().connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE nutrition_reader n
                SET pairing_id = %(next)s,
                    writes_enabled_at = CASE WHEN %(enable)s THEN now() ELSE NULL END
                WHERE n.pairing_id = %(current)s
                  AND (n.writes_enabled_at IS NULL) = %(enable)s
                  AND EXISTS (
                      SELECT 1 FROM auth_users u JOIN auth_user_roles r ON r.user_id = u.id
                      WHERE u.id = %(owner)s AND u.is_active AND r.role_name = 'owner'
                  )
                  AND (NOT %(enable)s OR (
                      n.granted_by = %(owner)s AND EXISTS (
                          SELECT 1 FROM user_profiles p WHERE p.id = n.profile_id AND p.is_active
                      )
                  ))
                RETURNING n.profile_id
                """,
                {"next": uuid4(), "current": pairing_id, "enable": enable, "owner": owner_id},
            )
            if not cur.fetchone():
                raise ConflictError("Refresh the page and check the pairing, owner and active profile.")
