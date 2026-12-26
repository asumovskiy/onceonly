import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns
from uuid import uuid4

from .models import InsufficientStock, KeyMismatch, Receipt, RunSpec

SCHEMA = Path(__file__).with_name("schema.sql")
CONFLICT = KeyMismatch().model_dump_json()
MAX_ATTEMPTS = 200
DELAY_MS = 1200


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    body: str
    outcome: str
    number: int
    delay_ms: int


class UnknownRun(Exception):
    pass


class RunFull(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


SUMMARY = """SELECT r.*, COUNT(a.number) AS total, COUNT(DISTINCT a.request_key) AS keys,
                    COUNT(CASE WHEN a.outcome = 'created' THEN 1 END) AS created,
                    COUNT(CASE WHEN a.outcome = 'replayed' THEN 1 END) AS replayed,
                    COUNT(CASE WHEN a.outcome = 'conflict' THEN 1 END) AS conflicts,
                    COUNT(CASE WHEN a.outcome = 'unavailable' THEN 1 END) AS unavailable
             FROM runs r LEFT JOIN attempts a ON a.run_id = r.id """


def _summary(db: sqlite3.Connection, run_id: str) -> dict:
    row = db.execute(SUMMARY + "WHERE r.id = ? GROUP BY r.id", (run_id,)).fetchone()
    if row is None:
        raise UnknownRun
    return dict(row)


class Store:
    def __init__(self, path: Path, *, timeout: float = 5):
        self.path = path
        self.timeout = timeout

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA.read_text(encoding="utf-8"))

    def create(self, spec: RunSpec) -> dict:
        run_id = uuid4().hex
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT INTO runs (id, started_at, scenario, planned, quantity, stock, remaining)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    _now(),
                    spec.scenario,
                    spec.planned,
                    spec.quantity,
                    spec.stock,
                    spec.stock,
                ),
            )
            return _summary(db, run_id)

    def reserve(self, run_id: str, key: str, quantity: int) -> Reply:
        started = perf_counter_ns()
        arrived = _now()
        with closing(self._connect()) as db, db:
            # Acquire the writer lock before the lookup. Two workers must never both see a miss.
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if run is None:
                raise UnknownRun
            number = db.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 FROM attempts WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            if number > MAX_ATTEMPTS:
                raise RunFull

            remaining = run["remaining"]
            decision = db.execute(
                "SELECT * FROM decisions WHERE run_id = ? AND request_key = ?", (run_id, key)
            ).fetchone()
            if decision:
                # Quantity is the entire validated payload for this single-product endpoint.
                if decision["quantity"] != quantity:
                    status, body, outcome = 409, CONFLICT, "conflict"
                else:
                    status, body, outcome = decision["status"], decision["body"], "replayed"
            else:
                if quantity <= remaining:
                    remaining -= quantity
                    db.execute("UPDATE runs SET remaining = ? WHERE id = ?", (remaining, run_id))
                    status, outcome = 201, "created"
                    result = Receipt(
                        reservation_id=f"RSV-{uuid4().hex[:12].upper()}",
                        quantity=quantity,
                        remaining=remaining,
                    )
                else:
                    status, outcome = 409, "unavailable"
                    result = InsufficientStock(remaining=remaining)
                body = result.model_dump_json()
                db.execute(
                    """INSERT INTO decisions (run_id, request_key, quantity, status, body)
                       VALUES (?, ?, ?, ?, ?)""",
                    (run_id, key, quantity, status, body),
                )

            delay = DELAY_MS if run["scenario"] == "timeout" and number == 1 else 0
            elapsed = (perf_counter_ns() - started) // 1000
            db.execute(
                """INSERT INTO attempts (run_id, number, request_key, quantity, outcome, arrived_at,
                                         elapsed_us, remaining, delay_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, number, key, quantity, outcome, arrived, elapsed, remaining, delay),
            )
            return Reply(status, body, outcome, number, delay)

    def history(self, limit: int) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                SUMMARY
                + """WHERE r.rowid IN (SELECT rowid FROM runs ORDER BY rowid DESC LIMIT ?)
                             GROUP BY r.rowid ORDER BY r.rowid DESC""",
                (limit,),
            )
            return [dict(row) for row in rows]

    def detail(self, run_id: str) -> dict:
        with closing(self._connect()) as db, db:
            # Read both the balance and the journal from the same WAL snapshot.
            db.execute("BEGIN")
            run = _summary(db, run_id)
            rows = db.execute(
                """SELECT a.number, a.request_key AS key, a.quantity, a.outcome, a.arrived_at,
                          a.elapsed_us, a.remaining, a.delay_ms, d.status, d.body
                   FROM attempts a JOIN decisions d USING (run_id, request_key)
                   WHERE a.run_id = ? ORDER BY a.number""",
                (run_id,),
            )
            attempts = []
            for row in rows:
                entry = dict(row)
                body = entry.pop("body")
                if entry["outcome"] == "conflict":
                    entry["status"], body = 409, CONFLICT
                entry["response"] = json.loads(body)
                attempts.append(entry)
            return {**run, "attempts": attempts}
