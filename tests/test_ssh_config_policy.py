"""The SSH leg built from ``shell=`` reads the user's ``~/.ssh/config``.

Precedence is the one ``ssh`` has, plus TrueNAS's administrative login as the
last default: a user or port in ``shell`` wins over the file's ``User``/``Port``,
the file wins over ``root`` and 22. The file is the fake home's
(``tests/conftest.py``), and the server is asyncssh on 127.0.0.1, which records
the user each login asked for.
"""

import asyncio
import contextlib
import sys
import threading
import time

import pytest

from pytruenas import TrueNASClient
from pytruenas.host import TrueNASConfig

pytestmark = pytest.mark.requires("asyncssh")


@contextlib.contextmanager
def _ssh_server():
    """An SSH server that lets anyone in and records each login's user."""
    import asyncssh

    logins = []

    class _Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            logins.append(username)
            return False

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    async def start():
        key = asyncssh.generate_private_key("ssh-ed25519")
        return await asyncssh.listen(
            "127.0.0.1", 0, server_host_keys=[key], server_factory=_Server
        )

    listener = asyncio.run_coroutine_threadsafe(start(), loop).result(30)
    port = listener.sockets[0].getsockname()[1]

    async def stop():
        listener.close()
        await listener.wait_closed()

    try:
        yield port, logins
    finally:
        # On the loop's own thread: asyncio is not thread-safe, and a Proactor
        # loop that sees its pending accept aborted before it is marked
        # cancelled never closes the socket it made for that accept.
        asyncio.run_coroutine_threadsafe(stop(), loop).result(30)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(30)
        loop.close()


@pytest.fixture(scope="module")
def server():
    with _ssh_server() as running:
        yield running


def _login_user(server, shell):
    """The user the server saw when ``shell=`` connected."""
    _, logins = server
    client = TrueNASClient("wss://nas", autologin=False, shell=shell, verify=False)
    try:
        del logins[:]
        client.ssh
        return logins[-1]
    finally:
        client.close()


def _write_config(home, text):
    (home / ".ssh" / "config").write_bytes(text.encode())


def test_an_alias_takes_hostname_port_and_user_from_the_file(server, fake_home):
    port, _ = server
    _write_config(
        fake_home, f"Host nasalias\n  HostName 127.0.0.1\n  Port {port}\n  User admin\n"
    )
    assert _login_user(server, "nasalias") == "admin"


def test_with_no_user_anywhere_the_login_is_root(server, fake_home):
    port, _ = server
    _write_config(fake_home, f"Host nasalias\n  HostName 127.0.0.1\n  Port {port}\n")
    assert _login_user(server, "nasalias") == "root"


def test_a_user_in_shell_wins_over_the_file(server, fake_home):
    port, _ = server
    _write_config(
        fake_home, f"Host nasalias\n  HostName 127.0.0.1\n  Port {port}\n  User admin\n"
    )
    assert _login_user(server, "ssh://ops@nasalias") == "ops"


def test_a_port_in_shell_wins_over_the_file(server, fake_home):
    port, _ = server
    _write_config(fake_home, "Host 127.0.0.1\n  Port 1\n  User admin\n")
    assert _login_user(server, f"127.0.0.1:{port}") == "admin"


def test_without_a_config_file_the_login_is_root(server):
    port, _ = server
    assert _login_user(server, f"127.0.0.1:{port}") == "root"


def test_no_port_in_shell_leaves_it_to_the_config():
    """``None`` is hostctl's "the config's Port, else 22"."""
    config = TrueNASConfig.from_target("wss://nas", shell="nas")
    assert config.ssh.port is None
    assert config.ssh.username is None


@pytest.mark.skipif(sys.platform != "win32", reason="the Proactor loop is Windows'")
def test_stopping_the_server_closes_the_socket_of_its_pending_accept(monkeypatch):
    """Cancelling an accept aborts it and only then marks it cancelled; the
    pause between the two gives a loop on another thread time to act."""
    from asyncio import windows_events

    made = []
    make = windows_events.IocpProactor._get_accept_socket

    def make_and_record(self, family):
        made.append(make(self, family))
        return made[-1]

    future = windows_events._OverlappedFuture
    abort = future._cancel_overlapped

    def abort_and_pause(self):
        abort(self)
        time.sleep(0.5)

    monkeypatch.setattr(
        windows_events.IocpProactor, "_get_accept_socket", make_and_record
    )
    monkeypatch.setattr(future, "_cancel_overlapped", abort_and_pause)
    with _ssh_server():
        pass
    # Asked of the sockets, not of warnings: a captured log record holds the
    # failed accept's traceback, so its socket, until after the test.
    assert made and [s.fileno() for s in made] == [-1] * len(made)
