"""Local operator diagnostics. No arbitrary input, generated text or application writes."""

import argparse
import json

from pete_e.application.composition import provide_ai_service
from pete_e.application.ai_service import MealEstimate
from pete_e.infrastructure.ai_usage import UsageLedger
from pete_e.infrastructure.postgres_dal import get_pool


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "usage", "probe", "estimate"])
    parser.add_argument("--profile", type=int)
    parser.add_argument("--allow-paid-request", action="store_true")
    args = parser.parse_args(argv)
    if args.action != "status" and (not args.profile or args.profile < 1):
        parser.error("An explicit positive --profile is required.")
    if args.action == "usage":
        try:
            rows = UsageLedger(get_pool()).summary(args.profile)
        except Exception:
            print("ledger_unavailable")
            return 1
        print(json.dumps(rows, default=int))
        return 0
    service = provide_ai_service()
    if args.action == "status":
        print(
            json.dumps(
                {
                    "status": service.status,
                    "routes": list(service.policy.routes) if service.policy else [],
                }
            )
        )
        return 0 if service.status in ("disabled", "configured") else 1
    if not args.allow_paid_request:
        parser.error("A live probe requires --allow-paid-request.")
    if args.action == "probe":
        result = service.probe(args.profile)
    else:
        result = service.estimate(
            args.profile, "One medium banana, 120 grams without peel."
        )
    status = result.status
    if isinstance(result.value, MealEstimate) and not result.value.ingredients:
        status = "unidentified"
    print(json.dumps({"status": status, "request_id": str(result.request_id)}))
    return 0 if status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
