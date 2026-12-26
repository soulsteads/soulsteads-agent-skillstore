"""Only the isolated published-Python cutover listener imports this fixture.

Python's HTTPServer.server_bind calls socket.getfqdn after binding, before
Skillstore announces its actual port. Name-service latency for the literal
loopback address is unrelated to registry, authorization, or cutover behavior.
Keep this test deterministic without modifying the installed wheel or the
host's resolver. All other name lookups retain normal behavior.
"""
import socket


_original_getfqdn = socket.getfqdn


def _fixture_getfqdn(name=""):
    if name == "127.0.0.1":
        return name
    return _original_getfqdn(name)


socket.getfqdn = _fixture_getfqdn
