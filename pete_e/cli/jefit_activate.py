"""Single isolated console action. No provider requests or token output."""

import json
import logging
import os
import sys


def main():
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    logging.disable(logging.CRITICAL)
    if os.geteuid() == 0 or len(sys.argv) != 1:
        sys.exit(1)
    from pete_e.infrastructure.postgres_dal import get_pool, get_database_url
    from pete_e.infrastructure.schema_migrations import inspect_database

    token, grant, first = json.loads(sys.stdin.buffer.read(4096))
    if not inspect_database(get_database_url()).compatible:
        sys.exit(1)
    activate_session(get_pool(), token, grant, first)


def activate_session(pool, token, grant, first):
    from pete_e.application.user_service import UserService
    from pete_e.infrastructure.jefit_operations import JefitOperations
    from pete_e.infrastructure.jefit_setup import activate
    from pete_e.infrastructure.user_repository import PostgresUserRepository

    user = UserService(PostgresUserRepository(pool)).validate_session_token(token)
    if not user or not user.is_owner:
        sys.exit(1)
    activate(pool, user, grant, first, JefitOperations(pool))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
