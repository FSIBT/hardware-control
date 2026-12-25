"""A limit for the requests of one client address, kept in memory."""

import ipaddress
import threading
from collections import OrderedDict

PERIOD = 60.0
MAX_CLIENTS = 10_000


def client_key(address: str | None) -> str:
    """What counts as one client: an IPv4 address or an IPv6 /64 network.

    A single computer usually has a whole /64 of IPv6 addresses to choose from.
    """
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return "unknown"
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((int(ip), 64), strict=False))


class RateLimiter:
    """Allows ``limit`` requests at once and ``limit`` per minute on average.

    Every worker process of the server counts for itself. At most
    ``max_clients`` clients are remembered; the one that was quiet for the
    longest time is forgotten first.
    """

    def __init__(self, limit: int, max_clients: int = MAX_CLIENTS):
        self.limit = limit
        self.max_clients = max_clients
        self._clients: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def wait(self, key: str, now: float) -> float:
        """Count a request of ``key``.

        Returns 0 if it is allowed, else the seconds until the next one is.
        ``now`` is a monotonic time.
        """
        rate = self.limit / PERIOD
        with self._lock:
            left, then = self._clients.pop(key, (float(self.limit), now))
            left = min(self.limit, left + (now - then) * rate)
            allowed = left >= 1
            if allowed:
                left -= 1
            self._clients[key] = (left, now)
            while len(self._clients) > self.max_clients:
                self._clients.popitem(last=False)
        return 0.0 if allowed else (1 - left) / rate
