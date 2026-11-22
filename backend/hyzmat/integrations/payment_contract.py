"""Pure validation for a hosted-payment URL; never accepts a client-chosen host."""
from urllib.parse import urlsplit


def checkout_url(value, hosts):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError("Invalid checkout URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.port not in {None, 443}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or "\\" in value
        or any(char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ValueError("Checkout host is not approved")
    return value
