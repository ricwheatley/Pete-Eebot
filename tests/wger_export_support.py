"""Synthetic provider transport. Never contacts a configured account."""

from collections import Counter
from copy import deepcopy
from urllib.parse import urlsplit

import requests

from pete_e.infrastructure.wger_client import WgerError

CATALOG_UUID = "00000000-0000-4000-8000-000000000615"


class WgerServer:
    def __init__(self):
        self.objects = {("exercise", 615): {"id": 615, "uuid": CATALOG_UUID}}
        self.next_ids = Counter()
        self.calls = []
        self.fail_before = None
        self.fail_after = None
        self.alter_read = None

    def send(self, method, url, **kwargs):
        path = urlsplit(url).path.removeprefix("/api/v2").strip("/")
        parts = path.split("/")
        kind = parts[0]
        body = deepcopy(kwargs.get("json", {}))
        self.calls.append((method, path, body))
        if self.fail_before == (method, kind):
            self.fail_before = None
            raise WgerError("Synthetic failure before provider processing")
        if method == "POST":
            assert len(parts) == 1
            self.next_ids[kind] += 1
            result = {"id": self.next_ids[kind], **body}
            self.objects[kind, result["id"]] = result
        else:
            # Export never lists by name/date, including public routines.
            assert len(parts) == 2, path
            key = kind, int(parts[1])
            if key not in self.objects:
                response = requests.Response()
                response.status_code = 404
                raise WgerError("Synthetic missing resource", response)
            result = self.objects[key]
            if method == "PATCH":
                result.update(body)
            elif method == "DELETE":
                del self.objects[key]
                result = None
            elif self.alter_read:
                result = self.alter_read(kind, deepcopy(result))
        if self.fail_after == (method, kind):
            self.fail_after = None
            raise WgerError("Synthetic lost response after provider processing")
        return deepcopy(result)

    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]
