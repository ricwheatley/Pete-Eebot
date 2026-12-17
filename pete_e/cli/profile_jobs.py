"""Explicit target options, exact retries, recipients and profile-local scheduling."""

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

import typer
from typer.core import TyperGroup

from pete_e.application.profile_commands import (
    PROFILE_OPERATIONS,
    inherited_target_scope,
    local_principal,
    prepare_command,
    run_target,
)
from pete_e.application.retired_programming import RETIRED_MESSAGE, require_supported_operation, retired
from pete_e.domain.command_target import current_target, date_in_zone
from pete_e.infrastructure.command_target_repository import CommandTargetRepository


def report_target(target):
    typer.echo(
        f"Command target: {target.id}; profile: {target.profile_id}; local date: {target.local_date}",
        err=True,
    )


class CommandExit(RuntimeError):
    def __init__(self, code):
        super().__init__(f"Command exited with code {code}")
        self.code = code


class ProfileCommandGroup(TyperGroup):
    def invoke(self, ctx):
        arguments = list(ctx._protected_args) + list(ctx.args)
        if arguments and retired(arguments[0]):
            raise typer.BadParameter(RETIRED_MESSAGE)
        if not arguments or arguments[0] not in PROFILE_OPERATIONS:
            return super().invoke(ctx)
        # Parse first so real help exits locally and malformed/unknown inputs
        # never enter the durable command. A literal option value is not help.
        command = self.get_command(ctx, arguments[0])
        if command is None:
            return super().invoke(ctx)
        with command.make_context(arguments[0], arguments[1:], parent=ctx):
            pass
        with inherited_target_scope():
            if current_target() is not None:
                return super().invoke(ctx)
            target = prepare_command(
                principal=local_principal(),
                operation=arguments[0],
                parameters={"cli_arguments": arguments},
                profile_id=ctx.params.get("profile_id"),
                request_key=ctx.params.get("request_key"),
            )
            report_target(target)

            def invoke_command():
                try:
                    return super(ProfileCommandGroup, self).invoke(ctx)
                except typer.Exit as exc:
                    if exc.exit_code:
                        raise CommandExit(exc.exit_code) from exc
                    return None

            try:
                return run_target(target, callback=invoke_command)
            except CommandExit as exc:
                raise typer.Exit(exc.code) from exc


app = typer.Typer(
    help="Retained profile command requests, recipients and schedule enumeration."
)


@app.command("retry")
def retry(ctx: typer.Context, target_id: str):
    repository = CommandTargetRepository()
    target = repository.get(target_id)
    if retired(target.operation):
        raise typer.BadParameter(RETIRED_MESSAGE)
    # Local operator may request recovery, but original actor authority still governs execution.
    callback = None
    if "cli_arguments" in target.parameters:
        arguments = target.parameters["cli_arguments"]
        if (
            not arguments
            or arguments[0] != target.operation
            or target.operation not in PROFILE_OPERATIONS
        ):
            raise typer.BadParameter(
                "Stored CLI arguments disagree with command identity"
            )
        root = ctx.find_root().command

        def callback():
            code = root.main(
                args=list(arguments), prog_name="pete", standalone_mode=False
            )
            if code:
                raise CommandExit(code)

    try:
        result = run_target(target, callback=callback)
    except CommandExit as exc:
        raise typer.Exit(exc.code) from exc
    if result is not None:
        typer.echo(str(result))
    if result is False or getattr(result, "success", True) is False:
        raise typer.Exit(1)


@app.command("recipient-bind")
def recipient_bind(
    profile_id: int, user_id: int, bot_id: str, telegram_user_id: str, chat_id: str
):
    from pete_e.domain.auth import AuthenticatedPrincipal, PROFILE_MANAGE_ALL_SCOPE

    principal = AuthenticatedPrincipal.for_machine(
        "recipient-cli", auth_scheme="cli", scopes=(PROFILE_MANAGE_ALL_SCOPE,)
    )
    row = CommandTargetRepository().bind_recipient(
        principal=principal,
        profile_id=profile_id,
        user_id=user_id,
        bot_id=bot_id,
        telegram_user_id=telegram_user_id,
        chat_id=chat_id,
    )
    typer.echo(str(row["id"]))


@app.command("recipient-revoke")
def recipient_revoke(recipient_id: str):
    repository = CommandTargetRepository()
    with repository.pool.connection() as conn:
        conn.execute(
            "UPDATE profile_delivery_recipients SET active=false WHERE id=%s AND active",
            (recipient_id,),
        )


def scheduled_targets(operation, *, repository=None, now=None, on_error=None):
    require_supported_operation(operation)
    repository = repository or CommandTargetRepository()
    now = now or datetime.now(timezone.utc)
    slots = {
        "startup": ("00:00", set(range(7))),
        "daily": ("05:40", {0, 1, 2, 3, 4}),
        "message_resend": ("20:30", {6}),
    }
    slot, weekdays = slots[operation]
    from zoneinfo import ZoneInfo

    with repository.pool.connection() as conn:
        profiles = conn.execute(
            "SELECT id,timezone FROM user_profiles WHERE is_active ORDER BY id"
        ).fetchall()
    for profile_id, zone in profiles:
        try:
            instant = now.astimezone(ZoneInfo(zone))
            if instant.weekday() not in weekdays or instant.strftime("%H:%M") < slot:
                continue
            key = uuid5(
                NAMESPACE_URL,
                f"pete-schedule:{operation}:{profile_id}:{date_in_zone(zone, now)}",
            )
            yield repository.prepare(
                principal=local_principal("profile-scheduler", scheme="system"),
                operation="sync" if operation == "startup" else operation,
                parameters={"days": 3, "retries": 3}
                if operation in {"daily", "startup"}
                else (
                    {"message_type": "plan"} if operation == "message_resend" else {}
                ),
                target_id=key,
                profile_id=profile_id,
                now=now,
                expected_zone=zone,
            )
        except Exception as exc:
            if on_error:
                on_error(profile_id, exc)
            else:
                typer.echo(
                    f"Scheduled profile {profile_id} unavailable: {type(exc).__name__}",
                    err=True,
                )


@app.command("scheduled")
def scheduled(operation: str):
    if retired(operation):
        raise typer.BadParameter(RETIRED_MESSAGE)
    if operation not in {"startup", "daily", "message_resend"}:
        raise typer.BadParameter("Use startup, daily or message_resend")
    failed = False
    preparation_errors = []
    repository = CommandTargetRepository()
    for target in scheduled_targets(
        operation,
        repository=repository,
        on_error=lambda profile, exc: preparation_errors.append((profile, exc)),
    ):
        try:
            # Polls catch missed local slots. An attempted command has its own
            # recovery path and must not be executed again every minute.
            with repository.pool.connection() as conn:
                if conn.execute(
                    "SELECT 1 FROM application_jobs WHERE command_target_id=%s LIMIT 1",
                    (target.id,),
                ).fetchone():
                    continue
            report_target(target)
            result = run_target(target)
            if result is False or getattr(result, "success", True) is False:
                failed = True
        except Exception as exc:
            failed = True
            typer.echo(
                f"Profile {target.profile_id}, target {target.id}: {exc}", err=True
            )
    for profile, exc in preparation_errors:
        typer.echo(
            f"Scheduled profile {profile} unavailable: {type(exc).__name__}", err=True
        )
    if failed or preparation_errors:
        raise typer.Exit(1)


def root_options(
    profile_id: int | None = typer.Option(None, "--profile-id", min=1),
    request_key: str | None = typer.Option(None, "--request-key"),
):
    """Resolve profile selection once; --request-key reuses an exact saved request."""
    pass
