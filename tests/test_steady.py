import threading

from mfs.river import money_river_html, river_payload
from mfs.steady import CandleStore, signature
from mfs.visuals import ticker_html, ticker_payload


def test_first_load_waits_and_uses_first_load_wrapper():
    store, seen = CandleStore(), []
    data = store.get("k", "b1", lambda: {"A": 1}, first_load=lambda f: (seen.append(1), f())[1])
    assert data == {"A": 1} and seen == [1]


def test_same_bucket_does_not_fetch_again():
    store, calls = CandleStore(), []
    loader = lambda: (calls.append(1), {"A": len(calls)})[1]
    store.get("k", "b1", loader)
    assert store.get("k", "b1", loader) == {"A": 1}
    store.wait_idle()
    assert len(calls) == 1


def test_new_bucket_returns_old_data_at_once_and_refreshes_in_background():
    store, gate = CandleStore(), threading.Event()
    store.get("k", "b1", lambda: {"A": "old"})

    def slow():
        gate.wait(2)
        return {"A": "new"}

    assert store.get("k", "b2", slow) == {"A": "old"}          # no waiting: the old data is shown
    assert store.get("k", "b2", slow) == {"A": "old"}          # only one background fetch runs
    gate.set()
    store.wait_idle()
    assert store.get("k", "b2", slow) == {"A": "new"}


def test_failed_or_empty_refresh_keeps_old_data():
    store = CandleStore()
    store.get("k", "b1", lambda: {"A": 1})
    store.get("k", "b2", lambda: {})
    store.wait_idle()
    assert store.get("k", "b2", lambda: {}) == {"A": 1}

    def boom():
        raise RuntimeError("network down")

    store.get("k", "b3", boom)
    store.wait_idle()
    assert store.get("k", "b3", boom) == {"A": 1} and "network down" in store.last_error


def test_store_forgets_least_recently_used():
    store = CandleStore(max_keys=2)
    store.get("a", "b", lambda: {"x": 1})
    store.get("b", "b", lambda: {"x": 2})
    store.get("a", "b", lambda: {"x": 9})                      # 'a' used again
    store.get("c", "b", lambda: {"x": 3})
    assert set(store._items) == {"a", "c"}


def test_signature_is_stable_and_changes_with_numbers():
    p = river_payload([["IT", 5.0, 1.0]], [["Bank", 7.0, 2.0]], 2.0)
    assert signature(p) == signature(river_payload([["IT", 5.0, 1.0]], [["Bank", 7.0, 2.0]], 2.0))
    assert signature(p) != signature(river_payload([["IT", 5.1, 1.0]], [["Bank", 7.0, 2.0]], 2.1))


def test_pages_accept_new_numbers_without_reloading():
    river = money_river_html([["IT", 5.0, 1.0]], [["Bank", 7.0, 2.0]], 2.0, live=True)
    assert 'addEventListener("message"' in river and "ev.data.mfs" in river
    tape = ticker_html([{"k": "b", "t": "▲ BUY X"}])
    assert 'addEventListener("message"' in tape and "animationiteration" in tape
    assert ticker_payload([{"k": "b", "t": "x"}])["sec"] >= 25
