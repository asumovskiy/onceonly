# OnceOnly

OnceOnly is a local FastAPI lab for trying repeated HTTP requests against an inventory stored in SQLite. Each run starts with a separate stock count. A retry can return a receipt showing 99 units even if another order has since brought inventory down to 98. The journal records both values.

The chart plots server decision time in the order SQLite recorded the requests. Select a bar to inspect the request and response. A replay or conflict links back to the first decision for that key. The chart excludes any artificial response delay after the transaction commits.

![Twenty requests with one key produced one reservation and nineteen replays](docs/onceonly.png)

## Try it locally

Use Python 3.10 or later in a virtual environment. From the repository root:

```sh
python -m pip install .
python -m onceonly --open
```

Open <http://127.0.0.1:8765/> if the browser does not open automatically. The UI is in Russian. **Запустить тест** starts a fresh run. Select an entry in **Журнал запросов** to inspect the HTTP exchange or resend that request within the same run. **История** lists the 40 most recent runs and lets you compare any two. **Экспорт** downloads the full journal as CSV or a JSON report with response bodies.

Try these scenarios with 100 units in stock and one unit per request:

| Scenario | What the browser sends | Expected inventory |
| --- | --- | ---: |
| Параллельные запросы | 20 concurrent requests with the same key and quantity | 99 |
| Разные ключи | 20 requests with 20 distinct keys | 80 |
| Потеря ответа | The first response is delayed by 1.2 s after commit. The browser stops waiting at 350 ms and retries. | 99 |
| Конфликт данных | Reserve one unit, then request two with the same key | 99 |

The browser schedules a batch concurrently. Its connection pool can queue some requests. The test suite also exercises independent SQLite connections from threads and processes.

![Two runs with identical inventory but different key reuse](docs/comparison.png)

## Call the API

`POST /api/runs` creates an inventory. `planned`, `quantity` and `scenario` describe the experiment; the browser drives the requests. The special `timeout` scenario delays delivery of the first reservation response on the server. Use `GET /openapi.json` for the full schema.

The following example uses Python's standard library. With the server running, paste it into a Python REPL or save it as a script:

```python
import json
from urllib.request import Request, urlopen

base = "http://127.0.0.1:8765/api/runs"


def post(url, data, **headers):
    request = Request(
        url, json.dumps(data).encode(), {"Content-Type": "application/json", **headers}
    )
    with urlopen(request, timeout=10) as response:
        return response.headers.get("Idempotency-Replayed"), json.load(response)


_, run = post(base, {"stock": 10, "planned": 2, "quantity": 3})
url = f"{base}/{run['id']}/reservations"
key = {"Idempotency-Key": "order-17"}
first, receipt = post(url, {"quantity": 3}, **key)
second, retry = post(url, {"quantity": 3}, **key)
assert (first, second) == ("false", "true")
assert receipt == retry and receipt["remaining"] == 7
print(receipt)
```

Supply a single `Idempotency-Key` header with 1 to 64 ASCII characters. Start with a letter or digit. Additional characters may include `.`, `_` and `-`. Keys are case-sensitive and scoped to the run. The request body has exactly one field, `quantity`, an integer between 1 and 100.

| Condition | HTTP | Result |
| --- | --- | --- |
| New key, sufficient inventory | 201 | Reserve units and save the receipt. |
| New key, insufficient inventory | 409 | Save `insufficient_stock` and the current balance. |
| Same key and quantity | Original status | Return the original response bytes with `Idempotency-Replayed: true`. |
| Same key, different quantity | 409 | Return `key_mismatch` and leave the original decision intact. |
| Invalid input | 422 | Reject before entering the reservation transaction. |
| Journal already has 200 attempts | 429 | Reject further attempts in this run, including retries. |
| Write lock timeout | 503 | Retry with the same key after `Retry-After`. |

`GET /api/runs/{id}` returns a consistent snapshot. Each attempt has a sequence number, arrival time, decision, response, current balance and `elapsed_us`. This duration covers the database lookup and any lock wait up to the journal insert. It excludes the final commit, HTTP transport and simulated response delay. The `remaining` field in a replayed receipt is the original balance, which may differ from the current balance in the journal.

## Transaction boundary

Each reservation opens a SQLite connection and starts `BEGIN IMMEDIATE` before looking up `(run_id, request_key)`. SQLite permits one writer at a time. A second worker waits for the first decision to commit or roll back before looking up the key. The composite primary key enforces uniqueness. With one product and one validated field, comparing the stored integer is sufficient to detect a changed payload.

The stock update, stored HTTP response and journal entry commit together. A failed journal insert rolls back all three. A client disconnect after commit leaves a durable response for retries. The artificial delay runs after the connection closes. WAL mode lets readers see a consistent snapshot while the next request runs.

The guarantee covers stock in one local database for the lifetime of that run. It does not cover external payments, email delivery or other independent systems. A new run has its own keys. The service binds to loopback, has no user accounts and is intended for synthetic data on a trusted computer. Do not expose it as a shared service. SQLite serializes writes across runs, so timings here should not be used to estimate production throughput.

## Storage and development

On Windows, the database is `%LOCALAPPDATA%\OnceOnly\lab.sqlite3`. On other platforms the default is `$XDG_DATA_HOME/OnceOnly/lab.sqlite3` or `~/.local/share/OnceOnly/lab.sqlite3`. Use `--db path/to/another.sqlite3` to start with a separate database and `--port` to change ports. Runs persist across restarts. The history view limits the number of rows displayed; it does not remove old runs. Stop the server with Ctrl+C.

```sh
python -m pip install -e ".[dev,browser]"
ruff check .
ruff format --check .
python -m pytest -q
```

For the three end-to-end tests, install Chromium using `python -m playwright install chromium`, set `ONCEONLY_BROWSER=chromium` and run pytest again. Set `ONCEONLY_BROWSER=chrome` to use an installed Google Chrome instead. These tests start a temporary server on a free loopback port with a fresh database per test.

For a local Windows build, install `python -m pip install ".[build]"` and run `python tools/build_windows.py`. Start `dist/OnceOnly/OnceOnly.exe` with its `_internal` directory alongside it. The unsigned executable opens a browser by default; use `--no-open` to suppress it. The console must stay open while the server runs.

The UI uses locally bundled Latin and Cyrillic subsets of [Inter](https://github.com/rsms/inter), distributed under the [SIL Open Font License](src/onceonly/static/fonts/OFL.txt). No external scripts or online font requests are needed.
