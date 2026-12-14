"""Synthetic deadlines, with no provider sockets or credential files."""

import os
import signal
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from pete_e.domain.provider_connection import ConnectionUnavailable
from pete_e.infrastructure import jefit_https as tls

pytestmark = pytest.mark.contract


@pytest.fixture
def wire(monkeypatch):
    now = SimpleNamespace(value=0)
    monkeypatch.setattr(tls, "time", SimpleNamespace(monotonic=lambda: now.value))
    connection = MagicMock()
    factory = Mock(return_value=connection)
    monkeypatch.setattr(tls, "HTTPSConnection", factory)
    reply = connection.getresponse.return_value.__enter__.return_value
    reply.getheaders.return_value = []
    reply.read1.return_value = b""
    reply.status = 200
    timer = Mock()
    monkeypatch.setattr(
        tls,
        "signal",
        SimpleNamespace(
            SIGALRM=14,
            SIG_DFL=0,
            SIG_BLOCK=0,
            ITIMER_REAL=0,
            getsignal=lambda _: 0,
            getitimer=lambda _: (0, 0),
            pthread_sigmask=lambda *_: set(),
            setitimer=timer,
        ),
    )
    monkeypatch.delenv("SSLKEYLOGFILE", raising=False)
    return SimpleNamespace(
        connection=connection,
        factory=factory,
        reply=reply,
        now=now,
        timer=timer,
        check=Mock(),
    )


def exchange(wire, deadline=1):
    return tls._exchange(
        "/synthetic",
        {"Authorization": "Bearer synthetic"},
        deadline,
        before_send=wire.check,
    )


@pytest.mark.parametrize("stage", ["connect", "authorize", "write", "headers", "body"])
def test_no_progress_past_deadline(wire, stage):
    step = {
        "connect": wire.connection.connect,
        "authorize": wire.check,
        "write": wire.connection.request,
        "headers": wire.connection.getresponse,
        "body": wire.reply.read1,
    }[stage]

    def delayed(*args, **kwargs):
        wire.now.value = 1
        return step.return_value

    step.side_effect = delayed
    with pytest.raises(ConnectionUnavailable):
        exchange(wire)
    step.assert_called_once()
    if stage in ("connect", "authorize"):
        wire.connection.request.assert_not_called()
    if stage == "write":
        wire.connection.getresponse.assert_not_called()
    if stage == "headers":
        wire.reply.read1.assert_not_called()
    assert not wire.connection.auto_open
    wire.connection.close.assert_called_once()
    wire.timer.assert_called_with(0, 0)


def test_short_deadline_and_timer_cleanup(wire):
    assert exchange(wire).status_code == 200
    wire.factory.assert_called_once_with("www.jefit.com", timeout=1)
    wire.check.assert_called_once()
    wire.connection.request.assert_called_once()
    assert [c.args for c in wire.timer.call_args_list] == [(0, 1), (0, 0)]


@pytest.mark.parametrize(
    "reason", ["handler", "blocked", "timer", "expired", "thread", "trace"]
)
def test_timer_fails_closed(wire, reason, monkeypatch):
    if reason == "handler":
        tls.signal.getsignal = lambda _: 1
    if reason == "blocked":
        tls.signal.pthread_sigmask = lambda *_: {14}
    if reason == "timer":
        tls.signal.getitimer = lambda _: (1, 0)
    if reason == "expired":
        wire.now.value = 1
    if reason == "thread":
        monkeypatch.setattr(
            tls,
            "threading",
            SimpleNamespace(current_thread=lambda: 1, main_thread=lambda: 2),
        )
    if reason == "trace":
        monkeypatch.setenv("SSLKEYLOGFILE", "synthetic")
    with pytest.raises(ConnectionUnavailable):
        exchange(wire)
    wire.factory.assert_not_called()
    wire.timer.assert_not_called()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux owner console")
@pytest.mark.parametrize("stage", ["connect", "request", "getresponse", "read1"])
def test_kernel_interrupts_stalled_io_in_private_process(stage):
    code = """
import sys,time
from unittest.mock import MagicMock
from pete_e.infrastructure import jefit_https as tls
connection=MagicMock()
tls.HTTPSConnection=lambda *args,**kwargs: connection
reply=connection.getresponse.return_value.__enter__.return_value
reply.getheaders.return_value=[]
def stall(*args,**kwargs):
    print('stalled',flush=True)
    time.sleep(10)
name=sys.argv[1]
getattr(reply if name=='read1' else connection,name).side_effect=stall
tls._exchange('/synthetic',{},time.monotonic()+0.25,before_send=lambda:None)
"""
    process = subprocess.run(
        [sys.executable, "-c", code, stage],
        capture_output=True,
        env={"PATH": os.environ["PATH"]},
        timeout=6,
    )
    assert process.stdout == b"stalled\n"
    assert process.returncode == -signal.SIGALRM
