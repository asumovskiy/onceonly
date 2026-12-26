import json
import sqlite3
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from onceonly.models import RunSpec
from onceonly.store import MAX_ATTEMPTS, RunFull, Store, UnknownRun


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "inventory.sqlite3")
    instance.initialize()
    return instance


def test_existing_decision_survives_reopening_and_later_reservations(store):
    run = store.create(RunSpec(stock=10))["id"]
    original = store.reserve(run, "a", 2)
    store.reserve(run, "b", 3)
    reopened = Store(store.path)
    reopened.initialize()
    reply = reopened.reserve(run, "a", 2)
    assert reply.body == original.body
    assert reply.status == original.status == 201
    assert json.loads(reply.body)["remaining"] == 8
    report = reopened.detail(run)
    assert report["remaining"] == report["attempts"][-1]["remaining"] == 5
    assert (report["created"], report["replayed"], report["keys"]) == (2, 1, 2)


def test_same_key_race_with_different_payloads(store):
    run = store.create(RunSpec())["id"]
    gate = Barrier(20, timeout=15)

    def reserve(n):
        gate.wait()
        return store.reserve(run, "same-key", n % 2 + 1)

    with ThreadPoolExecutor(20) as workers:
        replies = list(workers.map(reserve, range(20)))
    winner = next(r for r in replies if r.outcome == "created")
    assert Counter(r.outcome for r in replies) == {"created": 1, "replayed": 9, "conflict": 10}
    assert {r.body for r in replies if r.status == 201} == {winner.body}
    report = store.detail(run)
    assert report["remaining"] == 100 - json.loads(winner.body)["quantity"]
    assert [a["number"] for a in report["attempts"]] == list(range(1, 21))


def test_many_keys_cannot_oversell_the_last_units(store):
    run = store.create(RunSpec(stock=17))["id"]
    with ThreadPoolExecutor(16) as pool:
        replies = list(pool.map(lambda n: store.reserve(run, f"key-{n}", 3), range(32)))
    assert Counter(r.status for r in replies) == {201: 5, 409: 27}
    report = store.detail(run)
    assert report["remaining"] == 2
    assert report["unavailable"] == 27
    assert all(a["remaining"] >= 0 for a in report["attempts"])


def _independent_writer(path, run):
    return Store(path).reserve(run, "order-1", 1)


def test_independent_workers_share_the_decision(store):
    run = store.create(RunSpec())["id"]
    with ProcessPoolExecutor(3) as workers:
        replies = list(workers.map(_independent_writer, [store.path] * 9, [run] * 9))
    assert len({r.body for r in replies}) == 1
    assert sum(r.outcome == "created" for r in replies) == 1
    assert store.detail(run)["remaining"] == 99


def test_journal_failure_rolls_back_the_reservation_and_the_key(store):
    run = store.create(RunSpec(stock=12))["id"]
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("""CREATE TRIGGER fail_log BEFORE INSERT ON attempts
                      BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
            store.reserve(run, "k1", 5)
        db.execute("DROP TRIGGER fail_log")
    rolled_back = store.detail(run)
    assert rolled_back["remaining"] == 12 and not rolled_back["attempts"]
    retry = store.reserve(run, "k1", 5)
    assert retry.outcome == "created" and retry.number == 1
    assert store.detail(run)["remaining"] == 7


def test_busy_writer_does_not_consume_the_key(store):
    run = store.create(RunSpec())["id"]
    with closing(sqlite3.connect(store.path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            Store(store.path, timeout=0.01).reserve(run, "waiting", 1)
    assert store.reserve(run, "waiting", 1).outcome == "created"


def test_journal_limit_does_not_change_the_balance(store):
    run = store.create(RunSpec())["id"]
    for _ in range(MAX_ATTEMPTS):
        store.reserve(run, "first", 1)
    with pytest.raises(RunFull):
        store.reserve(run, "extra", 5)
    report = store.detail(run)
    assert report["remaining"] == 99 and report["total"] == MAX_ATTEMPTS


def test_unknown_run_is_never_created_by_a_retry(store):
    with pytest.raises(UnknownRun):
        store.reserve("missing", "example", 1)
    assert store.history(10) == []
