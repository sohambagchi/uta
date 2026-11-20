"""The feed client (one connection, replaced hourly) and the collector's pacing on failures."""

import pytest
import requests

from uta import collector, db, gtfs_static, http


@pytest.fixture(autouse=True)
def live_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UTA_LIVE_DIR", str(tmp_path))


class FakeSession:
    opened = []

    def __init__(self):
        self.headers, self.closed, self.status = {}, False, 200
        FakeSession.opened.append(self)

    def get(self, url, timeout):
        resp = requests.Response()
        resp.status_code, resp._content, resp.url = self.status, b"x", url
        return resp

    def close(self):
        self.closed = True


def test_client_keeps_one_connection_and_replaces_it_hourly(monkeypatch):
    FakeSession.opened = []
    now = [1000.0]
    monkeypatch.setattr(http.requests, "Session", FakeSession)
    monkeypatch.setattr(http.time, "monotonic", lambda: now[0])
    c = http.Client(max_age=3600)
    for _ in range(3):
        c.get("u", timeout=1)
        now[0] += 1000
    assert len(FakeSession.opened) == 1
    c.get("u", timeout=1)                               # 3000 s old: still kept
    now[0] += 600
    c.get("u", timeout=1)                               # 3600 s old: replaced
    first, second = FakeSession.opened
    assert first.closed and not second.closed
    assert second.headers["User-Agent"].startswith("uta-collector")
    second.status = 503
    with pytest.raises(requests.HTTPError):
        c.get("u", timeout=1)


class Clock:
    """A stop flag whose waits advance collector.time.time; stops after `polls` waits."""

    def __init__(self, polls):
        self.t, self.waits, self.polls = 1_000_000.0, [], polls

    def is_set(self):
        return len(self.waits) >= self.polls

    def wait(self, s):
        self.waits.append(s)
        self.t += s


def run(tmp_path, monkeypatch, polls, results, refresh):
    clock = Clock(polls)
    monkeypatch.setattr(collector.time, "time", lambda: clock.t)
    out = iter(results)
    monkeypatch.setattr(collector, "poll_once", lambda *a, **k: dict(next(out)))
    monkeypatch.setattr(gtfs_static, "refresh", refresh)
    collector.run(str(tmp_path / "t.db"), stop_flag=clock)
    return clock


def with_feed(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    db.init(c)
    with c:
        db.set_meta(c, "gtfs_feed_version", "v1")
    c.close()


def test_consecutive_failures_back_off_and_a_success_resets(tmp_path, monkeypatch):
    with_feed(tmp_path)
    err, ok = {"error": "503"}, {}
    clock = run(tmp_path, monkeypatch, 9, [err, err, err, err, err, ok, err, ok, err], lambda c: False)
    assert clock.waits == [10, 20, 40, 60, 60, 10, 10, 10, 10]


def test_alternating_failures_never_back_off(tmp_path, monkeypatch):
    with_feed(tmp_path)
    clock = run(tmp_path, monkeypatch, 6, [{"error": "503"}, {}] * 3, lambda c: False)
    assert clock.waits == [10] * 6


def test_failed_static_download_is_retried_later_not_every_poll(tmp_path, monkeypatch):
    with_feed(tmp_path)
    tries = []

    def refresh(conn):
        tries.append(clock_t())
        raise requests.ConnectionError("503")

    clock_t = lambda: collector.time.time()             # noqa: E731
    clock = run(tmp_path, monkeypatch, 400, [{}] * 400, refresh)
    assert [t - tries[0] for t in tries] == [0, collector.STATIC_RETRY_S, 2 * collector.STATIC_RETRY_S]
    assert clock.waits == [10] * 400


def test_without_a_feed_the_static_download_is_retried_every_minute(tmp_path, monkeypatch):
    tries = []

    def refresh(conn):
        tries.append(1)
        raise requests.ConnectionError("503")

    clock = run(tmp_path, monkeypatch, 3, [], refresh)
    assert len(tries) == 3 and clock.waits == [collector.BACKOFF_MAX_S] * 3
