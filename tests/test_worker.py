from github_webhook_relay.routine_client import FATAL, OK, RETRY, FireResult
from github_webhook_relay.store import FAILED, PENDING, SENT, DeliveryStore
from github_webhook_relay.worker import RelayWorker


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class ScriptedClient:
    def __init__(self, results):
        self.results = list(results)
        self.texts = []

    def fire(self, text):
        self.texts.append(text)
        return self.results.pop(0)


def make(results, **kw):
    clock = Clock()
    store = DeliveryStore(":memory:")
    client = ScriptedClient(results)
    worker = RelayWorker(store, client, backoff_base=5, backoff_max=60, clock=clock, **kw)
    return store, client, worker, clock


def test_duplicate_delivery_is_ignored():
    store = DeliveryStore(":memory:")
    assert store.add("d1", "push", "t")
    assert not store.add("d1", "push", "t")
    assert store.pending_count() == 1


def test_success():
    store, client, worker, clock = make([FireResult(OK, 200, "s1", "https://claude.ai/code/s1")])
    store.add("d1", "push", "hello", now=clock())
    worker.process_once()
    d = store.get("d1")
    assert d.status == SENT and d.attempts == 1 and d.session_url == "https://claude.ai/code/s1"
    assert client.texts == ["hello"]
    assert worker.process_once() is None


def test_retry_with_backoff_then_success():
    store, client, worker, clock = make([
        FireResult(RETRY, 503, error="overloaded"),
        FireResult(OK, 200, "s1", "u1"),
    ])
    store.add("d1", "push", "hello", now=clock())
    worker.process_once()
    d = store.get("d1")
    assert d.status == PENDING and d.attempts == 1 and d.next_attempt_at == clock() + 5
    assert worker.process_once() is None  # まだ時間が来ていない
    clock.t += 5
    worker.process_once()
    assert store.get("d1").status == SENT


def test_retry_after_is_respected():
    store, _, worker, clock = make([FireResult(RETRY, 429, retry_after=600, error="rate")])
    store.add("d1", "push", "x", now=clock())
    worker.process_once()
    assert store.get("d1").next_attempt_at == clock() + 600


def test_fatal_error_stops_immediately():
    store, _, worker, clock = make([FireResult(FATAL, 401, error="auth")])
    store.add("d1", "push", "x", now=clock())
    worker.process_once()
    d = store.get("d1")
    assert d.status == FAILED and d.last_error == "auth"


def test_gives_up_after_max_attempts():
    store, client, worker, clock = make([FireResult(RETRY, 500, error="e")] * 3, max_attempts=3)
    store.add("d1", "push", "x", now=clock())
    for _ in range(3):
        worker.process_once()
        clock.t += 1000
    assert store.get("d1").status == FAILED
    assert len(client.texts) == 3


def test_backoff_is_capped():
    _, _, worker, _ = make([])
    assert [worker.backoff(n) for n in (1, 2, 3, 4, 5)] == [5, 10, 20, 40, 60]


def test_prune_keeps_pending():
    store = DeliveryStore(":memory:")
    store.add("old-sent", "push", "x", now=0)
    store.mark_sent("old-sent", 1, None, None, now=0)
    store.add("old-pending", "push", "x", now=0)
    assert store.prune(100, now=1000) == 1
    assert store.get("old-sent") is None
    assert store.get("old-pending") is not None
