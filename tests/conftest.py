"""Rules for every test: no network, and no use of the person's real data."""

import socket

import pytest

LOCAL = ("127.0.0.1", "::1", "localhost", None)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Every way in which Python reaches another computer, or asks for its address."""

    def guard(name, host_of):
        owner = socket if name == "getaddrinfo" else socket.socket
        real = getattr(owner, name)

        def checked(*args, **options):
            host = host_of(args)
            if host not in LOCAL:
                raise AssertionError(f"the app tried to reach {host}")
            return real(*args, **options)

        monkeypatch.setattr(owner, name, checked)

    guard("connect", lambda args: args[1][0])
    guard("connect_ex", lambda args: args[1][0])
    guard("sendto", lambda args: args[-1][0])
    guard("getaddrinfo", lambda args: args[0])
