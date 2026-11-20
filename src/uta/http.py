"""The one HTTP client for UTA's feeds: a kept-alive connection, replaced hourly.

Polling opens no new connection per request (two requests every 10 s), and a fresh one
every SESSION_MAX_AGE_S still lets UTA's load balancer move us. Requests name the client.
"""

import time
from importlib import metadata

import requests

SESSION_MAX_AGE_S = 3600

try:
    USER_AGENT = f"uta-collector/{metadata.version('uta')}"
except metadata.PackageNotFoundError:      # running from a source tree
    USER_AGENT = "uta-collector"


class Client:
    def __init__(self, max_age: float = SESSION_MAX_AGE_S):
        self.max_age = max_age
        self.session: requests.Session | None = None
        self.opened = 0.0

    def get(self, url: str, timeout: float) -> requests.Response:
        now = time.monotonic()
        if self.session is None or now - self.opened >= self.max_age:
            self.close()
            self.session = requests.Session()
            self.session.headers["User-Agent"] = USER_AGENT
            self.opened = now
        resp = self.session.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp

    def close(self) -> None:
        if self.session is not None:
            self.session.close()
            self.session = None


client = Client()
