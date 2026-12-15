"""Dedicated Health Auto Export bearer endpoint. No cookie or general API key access."""

import asyncio
import re

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from pete_e.api_routes import dependencies
from pete_e.infrastructure import apple_push as store
from pete_e.infrastructure.postgres_dal import get_pool

router = APIRouter()
MAX_BYTES = 8 * 1024 * 1024


@router.post("/api/v1/health/ingest")
async def receive(request: Request):
    await run_in_threadpool(
        dependencies.enforce_command_rate_limit,
        request,
        "apple_push",
        max_requests=60,
        window_seconds=60,
    )
    headers = request.headers.getlist("authorization")
    match = (
        re.fullmatch(r"(?i:Bearer) (hae_[A-Za-z0-9_-]{43})", headers[0])
        if len(headers) == 1
        else None
    )
    if not match:
        raise HTTPException(401, "Apple Health upload token required.")
    key = store.fingerprint(match[1])
    try:
        pool = await run_in_threadpool(get_pool)
        if not await run_in_threadpool(store.authorized, pool, key):
            raise HTTPException(401, "Invalid upload token.")
        try:
            if (
                request.headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/json"
                or request.headers.get("content-encoding", "identity") != "identity"
            ):
                raise store.Rejected(415, "Send uncompressed JSON.")
            raw = bytearray()
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(raw) + len(chunk) > MAX_BYTES:
                        raise store.Rejected(
                            413, "Export exceeds 8 MiB. Split the export."
                        )
                    raw.extend(chunk)
        except store.Rejected as error:
            await run_in_threadpool(store.failed, pool, key, str(error))
            raise
        except TimeoutError:
            await run_in_threadpool(store.failed, pool, key, "Upload timed out.")
            raise HTTPException(408, "Upload timed out.") from None
        return await run_in_threadpool(store.ingest, pool, key, raw)
    except HTTPException:
        raise
    except store.Rejected as error:
        raise HTTPException(error.status, str(error)) from None
    except Exception:
        raise HTTPException(503, "Apple Health delivery unavailable.") from None
