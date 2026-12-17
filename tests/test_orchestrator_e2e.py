from __future__ import annotations


from pete_e.application.orchestrator import Orchestrator
from tests.di_utils import build_stub_container


def test_close_invokes_dal_close():
    calls = []

    class Closer:
        def close(self):
            calls.append("closed")
            """Perform close."""
        """Represent Closer."""

    container = build_stub_container(
        dal=Closer(),
    )
    orch = Orchestrator(container=container)

    orch.close()

    assert calls == ["closed"]
    """Perform test close invokes dal close."""
