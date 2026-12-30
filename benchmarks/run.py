"""
Measures the applications in ``apps`` with wrk and prints Markdown tables.

Runs inside the container; see README.md.
"""

import argparse
import json
import os
import re
import signal
import statistics
import subprocess
import time
import urllib.request
from pathlib import Path

import psycopg

SERVER_CORE = os.environ.get("SERVER_CORE", "0")
LOAD_CORE = os.environ.get("LOAD_CORE", "2")
CONNECTIONS = 32
WARM_UP = -1


def uvicorn(app, port, request_log):
    command = ["uvicorn", app, "--port", str(port)]
    command += ["--loop", "uvloop", "--http", "httptools"]
    if not request_log:
        command += ["--no-access-log", "--log-level", "warning"]
    return command


def gunicorn(app, port, request_log):
    command = ["gunicorn", app, "-b", f"127.0.0.1:{port}", "-w", "1"]
    command += ["-k", "gthread", "--threads", "16", "--keep-alive", "30"]
    command += ["--http-parser", "fast", "--log-level", "warning"]
    command += ["--no-control-socket"]
    if request_log:
        command += ["--access-logfile", "-"]
    return command


def patera(app, port, request_log):
    # Patera logs requests itself (REQUEST_LOG), so Uvicorn does not.
    return uvicorn(app, port, False) + ["--factory"]


FRAMEWORKS = {
    "Patera": (patera, "patera_app:create"),
    "FastAPI": (uvicorn, "fastapi_app:app"),
    "Flask": (gunicorn, "flask_app:app"),
    "Django": (gunicorn, "django_app:app"),
}

LUA_POST = """
wrk.method = "POST"
wrk.headers["Content-Type"] = "application/json"
"""


def lua_random_path(path, highest):
    """Every connection asks for random numbers, the same ones in every run."""
    return f"""
math.randomseed(7)
request = function()
  return wrk.format(nil, string.format("{path}", math.random({highest})))
end
"""


def lua_body(body):
    return f"{LUA_POST}wrk.body = [[{json.dumps(body)}]]\n"


LUA_ORDER = (
    LUA_POST
    + """
math.randomseed(7)
local body = '{"customer":"Ana","lines":[{"product_id":%d,"quantity":2},'
  .. '{"product_id":%d,"quantity":1},{"product_id":%d,"quantity":3}]}'
request = function()
  local r = math.random
  return wrk.format(nil, "/orders", nil,
    string.format(body, r(333), 333 + r(333), 666 + r(333)))
end
"""
)

ITEM = {"name": "x", "price": 2.5, "tags": ["a", "b"]}
ORDER = {
    "customer": "Ana",
    "lines": [{"product_id": i, "quantity": 2} for i in (3, 500, 999)],
}
QUOTE = {
    "customer": {
        "name": "Ana",
        "email": "ana@example.com",
        "address": {
            "street": "Main street 1",
            "city": "Maribor",
            "postcode": "2000",
            "country": "SI",
        },
    },
    "lines": [
        {
            "sku": f"SKU-{i}",
            "quantity": i % 5 + 1,
            "price": 995 + i,
            "discount": i % 4 * 5,
        }
        for i in range(20)
    ],
}

# key: (title, path and body of the check, script for wrk)
TESTS = {
    "json": ("Small JSON object", "/json", None, ""),
    "url": (
        "Integer from the URL",
        "/items/5",
        None,
        lua_random_path("/items/%d", 1000),
    ),
    "post": ("Small POST", "/items", ITEM, lua_body(ITEM)),
    "list": ("List of 100 models", "/items", None, ""),
    "nested": (
        "Nested POST",
        "/quote?express=true&currency=EUR",
        QUOTE,
        lua_body(QUOTE),
    ),
    "row": ("One row", "/products/5", None, lua_random_path("/products/%d", 1000)),
    "rows": ("100 rows", "/products", None, ""),
    "page": (
        "Filtered page",
        "/posts?min_views=500&page=3&per_page=20",
        None,
        lua_random_path("/posts?min_views=500&page=%d&per_page=20", 50),
    ),
    "detail": ("Detail page", "/posts/77", None, lua_random_path("/posts/%d", 10000)),
    "report": ("Report", "/report", None, ""),
    "order": ("Order (write)", "/orders", ORDER, LUA_ORDER),
}


def ask(port, path, body):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def cpu_seconds(session):
    """CPU time used so far by the processes of a server."""
    ticks = 0
    for folder in Path("/proc").iterdir():
        if folder.name.isdigit():
            try:
                stat = (folder / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:  # ended in the meantime
                continue
            if int(stat[3]) == session:
                ticks += int(stat[11]) + int(stat[12])
    return ticks / os.sysconf("SC_CLK_TCK")


def milliseconds(text):
    number, unit = re.fullmatch(r"([\d.]+)(us|ms|s|m)", text).groups()
    return float(number) * {"us": 0.001, "ms": 1, "s": 1000, "m": 60000}[unit]


class Server:
    def __init__(self, framework, request_log, port):
        self.framework = framework
        self.request_log = request_log
        self.port = port
        build, app = FRAMEWORKS[framework]
        self.output = Path(f"/tmp/server-{port}.txt")
        with self.output.open("w") as output:
            self.process = subprocess.Popen(
                ["taskset", "-c", SERVER_CORE, *build(app, port, request_log)],
                cwd="apps",
                env={**os.environ, "REQUEST_LOG": "1" if request_log else "0"},
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def wait(self):
        for _ in range(100):
            try:
                ask(self.port, "/json", None)
                return
            except OSError:
                time.sleep(0.2)
        self.fail("does not answer")

    def fail(self, problem):
        log = self.output.read_text()[-3000:]
        raise SystemExit(f"{self.framework} {problem}\n{log}")

    def stop(self):
        try:
            os.killpg(self.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def measure(self, path, script, seconds):
        used, start = cpu_seconds(self.process.pid), time.monotonic()
        output = subprocess.run(
            ["taskset", "-c", LOAD_CORE, "wrk", "-t1", f"-c{CONNECTIONS}"]
            + [f"-d{seconds}s", "--latency", "-s", script]
            + [f"http://127.0.0.1:{self.port}{path}"],
            capture_output=True,
            text=True,
        ).stdout
        used = cpu_seconds(self.process.pid) - used
        if "Requests/sec" not in output or "Non-2xx" in output:
            self.fail(f"failed under load at {path}\n{output}")
        errors = re.search(r"Socket errors: .*", output)
        return {
            "requests": int(re.search(r"(\d+) requests in", output)[1]),
            "per_second": float(re.search(r"Requests/sec:\s+(\S+)", output)[1]),
            "median_ms": milliseconds(re.search(r"\s50%\s+(\S+)", output)[1]),
            "p99_ms": milliseconds(re.search(r"\s99%\s+(\S+)", output)[1]),
            "cpu": round(used / (time.monotonic() - start), 2),
            "errors": errors[0] if errors else None,
        }


def check_responses(servers, tests):
    """All applications have to give the same answers."""
    for key in tests:
        _, path, body, _ = TESTS[key]
        first = None
        for server in servers:
            try:
                answer = ask(server.port, path, body)
            except OSError as error:
                server.fail(f"failed at {path}: {error}")
            if key == "order":
                answer.pop("id")
            if first is None:
                first = answer
            if answer != first:
                raise SystemExit(f"{server.framework} differs at {path}: {answer}")


def check_orders(database, server, requests):
    """Every answered order has to be stored with its three lines."""
    orders, lines = database.execute(
        "SELECT (SELECT count(*) FROM orders), (SELECT count(*) FROM order_lines)"
    ).fetchone()
    if orders < requests or lines != 3 * orders:
        server.fail(f"stored {orders} orders, {lines} lines of {requests} requests")


def run(servers, tests, options, database):
    results = []
    for round_ in range(WARM_UP, max(options.rounds, options.log_rounds)):
        for key in tests:
            _, path, _, _ = TESTS[key]
            for server in servers if round_ % 2 else reversed(servers):
                rounds = options.log_rounds if server.request_log else options.rounds
                if round_ >= rounds:
                    continue
                if key == "order":
                    database.execute("TRUNCATE orders, order_lines")
                seconds = 1 if round_ == WARM_UP else options.seconds
                result = server.measure(path, f"/tmp/{key}.lua", seconds)
                if key == "order":
                    check_orders(database, server, result["requests"])
                if round_ != WARM_UP:
                    results.append(
                        {
                            "test": key,
                            "framework": server.framework,
                            "request_log": server.request_log,
                            **result,
                        }
                    )
        done = "Warm-up" if round_ == WARM_UP else f"Round {round_ + 1}"
        print(f"{done} finished", flush=True)
    return results


def print_table(title, results, request_log, tests, cell):
    print(f"\n{title}\n")
    print("| Test | " + " | ".join(FRAMEWORKS) + " |")
    print("| --- |" + " ---: |" * len(FRAMEWORKS))
    for key in tests:
        cells = []
        for framework in FRAMEWORKS:
            runs = [
                result
                for result in results
                if (result["test"], result["framework"], result["request_log"])
                == (key, framework, request_log)
            ]
            cells.append(cell(runs))
        print(f"| {TESTS[key][0]} | " + " | ".join(cells) + " |")


def median(runs, field):
    return statistics.median(run[field] for run in runs)


def speed(runs):
    value = median(runs, "per_second")
    return f"{round(value, -2 if value >= 2500 else -1):,.0f}"


def latency(runs):
    values = (median(runs, "median_ms"), median(runs, "p99_ms"))
    return " / ".join(f"{v:.1f}" if v < 10 else f"{v:.0f}" for v in values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tests", nargs="*", help=f"any of: {', '.join(TESTS)}")
    parser.add_argument("--rounds", type=int, default=5, help="without a request log")
    parser.add_argument("--log-rounds", type=int, default=3, help="with a request log")
    parser.add_argument("--seconds", type=int, default=2, help="length of one run")
    options = parser.parse_args()
    unknown = set(options.tests) - set(TESTS)
    if unknown:
        parser.error(f"unknown tests: {', '.join(sorted(unknown))}")
    if min(options.rounds, options.log_rounds) < 0 or options.seconds < 1:
        parser.error("rounds cannot be negative, and a run takes at least a second")
    tests = [key for key in TESTS if key in options.tests or not options.tests]
    modes = [
        request_log
        for request_log, rounds in ((False, options.rounds), (True, options.log_rounds))
        if rounds
    ]

    for key in tests:
        Path(f"/tmp/{key}.lua").write_text(TESTS[key][3])
    database = psycopg.connect("host=database user=bench dbname=bench", autocommit=True)
    servers = []
    try:
        for request_log in modes:
            for framework in FRAMEWORKS:
                servers.append(Server(framework, request_log, 9600 + len(servers)))
        for server in servers:
            server.wait()
        check_responses(servers, tests)
        print("All applications return the same JSON", flush=True)
        results = run(servers, tests, options, database)
    finally:
        for server in servers:
            server.stop()

    Path("results").mkdir(exist_ok=True)
    Path("results/results.json").write_text(json.dumps(results, indent=1))
    for request_log in modes:
        name = "with" if request_log else "without"
        print_table(
            f"Requests per second, {name} a request log",
            results,
            request_log,
            tests,
            speed,
        )
        print_table(
            f"Response times in ms, median / 99th percentile, {name} a request log",
            results,
            request_log,
            tests,
            latency,
        )
    if results:
        print(f"\nServer core at least {min(r['cpu'] for r in results):.0%} busy")
    for result in results:
        if result["errors"]:
            print(result["framework"], result["test"], result["errors"])


if __name__ == "__main__":
    main()
