"""Trust a SINGLE ingress hop only; ignore spoofed forwarding headers from other peers."""
import ipaddress


class TrustedProxyMiddleware:
    def __init__(self, app, networks):
        self.app = app
        self.networks = tuple(ipaddress.ip_network(value) for value in networks)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        forwarded = {b"forwarded", b"x-forwarded-for", b"x-forwarded-proto", b"x-forwarded-host"}
        scope = dict(scope)
        original = scope.get("headers", [])
        scope["headers"] = [(name, value) for name, value in original if name.lower() not in forwarded]
        peer = (scope.get("client") or ("", 0))[0]
        try:
            address = ipaddress.ip_address(peer)
            trusted = any(address in network for network in self.networks)
        except ValueError:
            trusted = False
        if trusted:
            proto = [v for k, v in original if k.lower() == b"x-forwarded-proto"]
            client = [v for k, v in original if k.lower() == b"x-forwarded-for"]
            # The ingress must REPLACE, not append, these headers. Reject chains/duplicates.
            if len(proto) == 1 and proto[0] in {b"http", b"https"}:
                secure = proto[0] == b"https"
                scope["scheme"] = ("wss" if secure else "ws") if scope["type"] == "websocket" else ("https" if secure else "http")
            if len(client) == 1:
                try:
                    ip = str(ipaddress.ip_address(client[0].decode("ascii")))
                    scope["client"] = (ip, 0)
                except (ValueError, UnicodeError):
                    pass
        return await self.app(scope, receive, send)
