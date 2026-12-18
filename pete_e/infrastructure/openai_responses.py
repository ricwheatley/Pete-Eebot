"""Stateless OpenAI Responses transport. No provider tools, redirects or remote media."""

from __future__ import annotations

from base64 import b64encode
import json
import logging
from math import isfinite
from time import monotonic, sleep

from pydantic import SecretStr
import requests

from pete_e.domain.ai import DailyTotals, Reply, Request, Usage

URL = "https://api.openai.com/v1/responses"


def payload(request: Request) -> dict:
    content = [{"type": "input_text", "text": request.text}]
    if request.jpeg:
        content.append(
            {
                "type": "input_image",
                "image_url": "data:image/jpeg;base64,"
                + b64encode(request.jpeg).decode("ascii"),
            }
        )
    body = dict(
        model=request.route.model,
        store=False,
        instructions=request.instructions,
        input=[dict(role="user", content=content)],
        max_output_tokens=request.route.max_output_tokens,
    )
    if request.schema:
        body["text"] = {
            "format": {
                "type": "json_schema",
                "name": request.schema.__name__,
                "strict": True,
                "schema": request.schema.model_json_schema(),
            }
        }
    if request.allow_daily_totals:
        body["parallel_tool_calls"] = False
        body["tools"] = [
            {
                "type": "function",
                "name": "read_daily_totals",
                "description": "Read today's nutrition totals for the current profile.",
                "parameters": DailyTotals.model_json_schema(),
                "strict": True,
            }
        ]
    return body


def parse(body: dict, request: Request, attempts: int) -> Reply:
    usage = None
    try:
        raw = body["usage"]
        details = raw.get("input_tokens_details", {})
        usage = Usage(
            input_tokens=raw["input_tokens"],
            output_tokens=raw["output_tokens"],
            cached_tokens=details.get("cached_tokens", 0),
            cache_write_tokens=details.get("cache_write_tokens", 0),
            reasoning_tokens=raw.get("output_tokens_details", {}).get(
                "reasoning_tokens", 0
            ),
        )
        if body["status"] != "completed" or body.get("error") is not None:
            raise ValueError
        (item,) = [item for item in body["output"] if item["type"] != "reasoning"]
        if item.get("status") != "completed":
            raise ValueError
        if (
            item["type"] == "function_call"
            and request.allow_daily_totals
            and item["name"] == "read_daily_totals"
        ):
            value = DailyTotals.model_validate_json(item["arguments"])
        elif item["type"] == "message" and item["role"] == "assistant":
            (part,) = item["content"]
            if part["type"] == "refusal":
                return Reply("refused", attempts, usage)
            text = part["text"]
            if (
                part["type"] != "output_text"
                or not isinstance(text, str)
                or not text.strip()
            ):
                raise ValueError
            value = request.schema.model_validate_json(text) if request.schema else text
        else:
            raise ValueError
        return Reply("success", attempts, usage, value)
    except (AttributeError, ValueError, KeyError, TypeError, RecursionError):
        return Reply("invalid_response", attempts, usage)


def _delay(headers) -> float:
    try:
        if "retry-after-ms" in headers:
            return float(headers["retry-after-ms"]) / 1000
        return float(headers.get("Retry-After", "0.5"))
    except ValueError:
        return float("inf")


class OpenAIResponses:
    def __init__(self, key: SecretStr):
        self._key = key

    def respond(self, request: Request) -> Reply:
        deadline = monotonic() + request.timeout_seconds
        with requests.Session() as session:
            session.trust_env = False
            for attempt in (1, 2):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return Reply("timeout", attempt - 1)
                try:
                    with session.post(
                        URL,
                        json=payload(request),
                        stream=True,
                        allow_redirects=False,
                        headers={
                            "Authorization": "Bearer " + self._key.get_secret_value(),
                            "X-Client-Request-Id": str(request.id),
                        },
                        timeout=(min(3, remaining), remaining),
                    ) as response:
                        code = response.status_code
                        if code == 429:
                            # Quota failures and unrecognised rejections cannot be
                            # fixed by a short retry. Bound the untrusted body.
                            data = next(response.iter_content(8192), b"")
                            try:
                                error = json.loads(data)["error"]["code"]
                            except (KeyError, TypeError, ValueError, RecursionError):
                                error = None
                            if error != "rate_limit_exceeded":
                                return Reply("rate_limited", attempt)
                            delay = _delay(response.headers)
                            failure = "rate_limited"
                        elif code in (400, 401, 403, 404, 413, 422):
                            return Reply("rejected", attempt)
                        elif code != 200:
                            # Never include response bodies, headers or meal data.
                            logging.getLogger(__name__).warning(
                                "AI provider unavailable request_id=%s http_status=%d",
                                request.id,
                                code,
                            )
                            return Reply("unavailable", attempt)
                        else:
                            data = bytearray()
                            for chunk in response.iter_content(16384):
                                if monotonic() > deadline:
                                    return Reply("timeout", attempt)
                                data.extend(chunk)
                                if len(data) > 1024 * 1024:
                                    return Reply("invalid_response", attempt)
                            return parse(json.loads(data), request, attempt)
                except requests.ConnectTimeout:
                    delay, failure = 0.5, "timeout"
                except requests.Timeout:
                    return Reply("timeout", attempt)
                except requests.RequestException:
                    return Reply("transport_error", attempt)
                except (ValueError, RecursionError):
                    return Reply("invalid_response", attempt)
                # Retry only unconnected requests and explicit rate rejections.
                if (
                    attempt == 2
                    or not isfinite(delay)
                    or not 0 <= delay <= 3
                    or monotonic() + delay >= deadline
                ):
                    return Reply(failure, attempt)
                sleep(max(delay, 0.1))
        raise AssertionError("Unreachable")
