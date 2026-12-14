"""Connection registry and lifecycle locks, using the existing runtime pool."""

from contextlib import contextmanager

from psycopg.rows import dict_row

from pete_e.domain.provider_connection import ConnectionUnavailable, ProviderConnection


def get_pool():
    # Explicit trial pools must never load production settings.
    from pete_e.infrastructure.postgres_dal import get_pool as default_pool

    return default_pool()


class PostgresConnectionRepository:
    def __init__(self, pool=None):
        self.pool = pool if pool is not None else get_pool()

    @staticmethod
    def _from_row(row):
        return ProviderConnection(**{k: v for k, v in row.items() if k != "created_at"})

    def select(self, provider, *, profile_id=None, connection_id=None):
        from pete_e.domain.command_target import current_target
        target = current_target()
        if target is not None:
            selected = target.connections.get(provider)
            if not selected or (profile_id is not None and profile_id != target.profile_id) or (connection_id is not None and str(connection_id) != selected):
                raise ConnectionUnavailable("Source is outside the retained command target")
            profile_id, connection_id = target.profile_id, selected
        if provider == "jefit" and profile_id is None and connection_id is None:
            raise ConnectionUnavailable("Explicit JEFIT source required")
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                if connection_id is not None:
                    cur.execute(
                        "SELECT * FROM provider_connections WHERE id=%s AND provider=%s",
                        (connection_id, provider),
                    )
                elif profile_id is not None:
                    cur.execute(
                        "SELECT * FROM provider_connections WHERE profile_id=%s AND provider=%s",
                        (profile_id, provider),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM provider_connections WHERE legacy_default AND provider=%s",
                        (provider,),
                    )
                row = cur.fetchone()
        if row is None or (profile_id is not None and row["profile_id"] != profile_id):
            raise ConnectionUnavailable(
                "No matching bound connection; explicit source binding is required"
            )
        return self._from_row(row)

    def register(self, binding):
        values = binding.identity()
        values["id"] = binding.id
        values["installation_id"] = binding.installation_id
        with self.pool.connection() as conn:
            # Serialize registration, including independent processes attempting the same source.
            conn.execute("SELECT pg_advisory_xact_lock(1300130013)")
            row = conn.execute(
                "SELECT is_active FROM user_profiles WHERE id=%s FOR SHARE",
                (binding.profile_id,),
            ).fetchone()
            if not row or not row[0]:
                raise ConnectionUnavailable(
                    "Binding requires an active persisted profile"
                )
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT * FROM provider_connections WHERE profile_id=%s AND provider=%s",
                    (binding.profile_id, binding.provider),
                )
                existing = cur.fetchone()
                if existing:
                    saved = self._from_row(existing)
                    if saved.identity() != binding.identity():
                        raise ConnectionUnavailable("Source rebinding is unsupported")
                    return saved
                if binding.provider == "jefit":
                    cur.execute(
                        "SELECT 1 FROM provider_connections WHERE provider='jefit' AND account_id=%s",
                        (binding.account_id,),
                    )
                    if cur.fetchone():
                        raise ConnectionUnavailable("JEFIT account already reserved")
                if binding.provider == "wger":
                    cur.execute(
                        "SELECT installation_id FROM provider_connections WHERE provider='wger' AND server_url=%s",
                        (binding.server_url,),
                    )
                    same_server = cur.fetchone()
                    if (
                        same_server
                        and same_server["installation_id"] != binding.installation_id
                    ):
                        raise ConnectionUnavailable(
                            "Server replacement requires a reviewed migration"
                        )
                columns = list(values)
                cur.execute(
                    "INSERT INTO provider_connections ("
                    + ",".join(columns)
                    + ") VALUES ("
                    + ",".join(["%s"] * len(columns))
                    + ") RETURNING *",
                    tuple(values.values()),
                )
                result = self._from_row(cur.fetchone())
                if binding.provider == "dropbox":
                    cur.execute(
                        "INSERT INTO provider_source_checkpoints (connection_id, last_file_processed_at) VALUES (%s, %s)",
                        (binding.id, binding.source_start_at),
                    )
                return result

    @contextmanager
    def lease(self, binding, *, require_connected=True, execution=True, history_end=None):
        with self.pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT * FROM provider_connections WHERE id=%s FOR NO KEY UPDATE",
                    (binding.id,),
                )
                row = cur.fetchone()
                if not row or self._from_row(row).identity() != binding.identity():
                    raise ConnectionUnavailable("Connection identity mismatch")
                if require_connected and not row["connected"]:
                    raise ConnectionUnavailable("Connection is disconnected")
                cur.execute(
                    "SELECT is_active FROM user_profiles WHERE id=%s FOR SHARE",
                    (binding.profile_id,),
                )
                profile = cur.fetchone()
                require_active = require_connected or (binding.provider == "jefit" and execution)
                if require_active and (not profile or not profile["is_active"]):
                    raise ConnectionUnavailable("Connection profile is inactive")
                if (
                    execution
                    and binding.provider == "wger"
                    and not binding.legacy_default
                ):
                    raise ConnectionUnavailable(
                        "Additional Wger execution is disabled until all selection, export, evidence and consumer gates pass"
                    )
                if execution and binding.provider == "wger":
                    from pete_e.infrastructure.workout_switch import load_switch

                    switch = load_switch(cur, binding.profile_id)
                    if switch and (history_end is None or history_end >= switch.first_day
                                   or binding.timezone_name != switch.source_zone):
                        raise ConnectionUnavailable("Wger execution fenced")
                if execution and binding.provider == "jefit":
                    from pete_e.domain.command_target import current_target
                    from pete_e.infrastructure.command_target_repository import CommandTargetRepository

                    target = current_target()
                    if target is not None:
                        CommandTargetRepository(self.pool).authorize_jefit(cur, target, binding)
                yield conn

    def disconnect(self, binding):
        with self.lease(binding, require_connected=False, execution=False) as conn:
            conn.execute(
                "UPDATE provider_connections SET connected=false WHERE id=%s",
                (binding.id,),
            )
