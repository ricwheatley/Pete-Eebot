"""Display only ledger facts. Never estimate historical costs at today's rates."""

from datetime import timedelta, timezone
from decimal import Decimal

from pete_e.application.exceptions import ForbiddenError
from pete_e.domain.ai import UseCase
from pete_e.domain.auth import AuthenticatedPrincipal

NAMES = {
    "conversation": "Pete",
    "nutrition": "Food",
    "probe": "Connection test",
    "coach": "Coaching",
}

HOLD_REASONS = {
    "pending": "Pete has no final result yet. The request may still be running.",
    "timeout": "Pete timed out before receiving token usage.",
    "transport_error": "The connection failed before Pete could verify usage.",
    "invalid_response": "Pete couldn’t verify the token counts in the response.",
    "unavailable": "The provider returned an unexpected status without confirmed token usage.",
}


def usd(nusd):
    """Keep even a single billionth visible. None is an unknown charge."""
    if nusd is None:
        return "Unknown"
    amount = Decimal(nusd) / 1_000_000_000
    dollars, fraction = f"{amount:,.9f}".split(".")
    return f"${dollars}.{fraction.rstrip('0').ljust(2, '0')}"


def _period(rows, period):
    items = [row for row in rows if row["period"] == period]

    def total(key):
        return sum(int(row[key] or 0) for row in items)

    return dict(
        estimate=total("estimated_nusd"),
        held=total("held_nusd"),
        requests=total("requests"),
        input_tokens=total("input_tokens"),
        output_tokens=total("output_tokens"),
        cached_tokens=total("cached_tokens"),
        limited=sum(r["requests"] for r in items if r["outcome"] == "limited"),
        groups=items,
    )


def _budget(usage, policy, profile_id):
    windows = []
    for key, title, limit in (
        ("day", "Today", policy.daily_nusd),
        ("month", "This month", policy.monthly_nusd),
    ):
        used = int(usage[key])
        held = int(usage[f"{key}_held"])
        windows.append(
            dict(
                title=title,
                limit=limit,
                used=used,
                left=max(0, limit - used),
                estimate=used - held,
                held=held,
            )
        )
    routes = []
    if profile_id in policy.profiles:
        for case, route in policy.routes.items():
            if case not in (UseCase.NUTRITION, UseCase.CONVERSATION):
                continue
            if not (
                policy.native_food if case == UseCase.NUTRITION else policy.native_talk
            ):
                continue
            routes.append(
                dict(
                    name=NAMES[case],
                    model=route.model,
                    pricing=route.pricing_version,
                    reservation=route.reservation,
                    blocked=any(row["left"] < route.reservation for row in windows),
                )
            )
    return dict(windows=windows, routes=routes)


def usage_view(user, profiles, ledger, ai):
    if not user.can_operate:
        raise ForbiddenError()
    principal = AuthenticatedPrincipal.for_user(user)
    profile = profiles.resolve_profile(None, principal=principal)
    if not profile.id or not profile.is_active:
        raise ForbiddenError()
    shared = (
        principal.is_owner
        and ai.status == "configured"
        and ai.policy is not None
        and ai.policy.enabled
    )
    try:
        snapshot = ledger.snapshot(profile.id, shared=shared)
    except PermissionError:
        raise ForbiddenError() from None
    except Exception:
        return dict(unavailable=True)
    stamp = snapshot["as_of"].astimezone(timezone.utc)
    by_date = {row["day"]: row for row in snapshot["days"]}
    days = []
    for offset in reversed(range(7)):
        day = stamp.date() - timedelta(days=offset)
        row = by_date.get(day, {})
        days.append(
            dict(
                day=day,
                estimate=int(row.get("estimated_nusd") or 0),
                held=int(row.get("held_nusd") or 0),
                requests=row.get("requests", 0),
            )
        )
    recent = [
        dict(row, started_at=row["started_at"].astimezone(timezone.utc))
        for row in snapshot["recent"]
    ]
    holds = [
        dict(
            row,
            started_at=row["started_at"].astimezone(timezone.utc),
            reason=HOLD_REASONS.get(row["outcome"], "Pete couldn’t confirm usage."),
        )
        for row in snapshot["holds"]
    ]
    return dict(
        unavailable=False,
        name=profile.display_name,
        as_of=stamp,
        days=days,
        recent=recent,
        holds=holds,
        peak=max(1, max(d["estimate"] for d in days)),
        today=_period(snapshot["summary"], "day"),
        month=_period(snapshot["summary"], "month"),
        status={"configured": "Configured", "disabled": "Off"}.get(
            ai.status, "Unavailable"
        )
        if user.is_owner
        else None,
        food=ai.allows_food(profile.id),
        talk=ai.allows_talk(profile.id),
        names=NAMES,
        budget=_budget(snapshot["budget"], ai.policy, profile.id) if shared else None,
    )
