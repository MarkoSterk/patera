# Benchmarks

Compares Patera with FastAPI, Flask and Django. The results, the tests and the conditions are described
in the [main README](../README.md#benchmarks).

## Running them

Only Docker with Compose is needed. From the root of the repository:

```sh
docker compose -f benchmarks/compose.yaml run --build --rm benchmark
docker compose -f benchmarks/compose.yaml down     # stop and delete the database
```

This measures the Patera code in your working copy. A full run takes about 20 minutes, during which the
computer should do nothing else. The tables are printed at the end, and every single run is saved in
`benchmarks/results/results.json`.

Options go at the end of the first command:

| Option | Default | Description |
| --- | --- | --- |
| `json`, `url`, `post`, `list`, `nested`, `row`, `rows`, `page`, `detail`, `report`, `order` | all | Tests to run. |
| `--rounds` | `5` | Rounds without a request log. |
| `--log-rounds` | `3` | Rounds with one; `0` leaves them out. |
| `--seconds` | `2` | Length of a single run. |

For example, a quick comparison of two tests:

```sh
docker compose -f benchmarks/compose.yaml run --build --rm benchmark json order --rounds 1 --log-rounds 0
```

Docker needs 7 CPU cores with the defaults: core 0 for the server, 2 for the load generator and 4 to 6
for PostgreSQL. With fewer, choose others, but do not let them overlap:

```sh
SERVER_CORE=0 LOAD_CORE=1 DATABASE_CORES=2-3 docker compose -f benchmarks/compose.yaml run --build --rm benchmark
```

Compare only results from the same computer. If the reported load of the server's core is well below
100%, something else was the limit, such as the load generator or the database.

## Files

| File | Content |
| --- | --- |
| `apps/patera_app`, `apps/fastapi_app.py`, `apps/flask_app.py`, `apps/django_app.py` | The four applications. |
| `apps/schemas.py` | Request and response models, used by all of them. |
| `apps/sqlalchemy_models.py` | Database models and queries of Patera, FastAPI and Flask. |
| `apps/django_models` | Database models of Django. |
| `data.sql` | Tables and rows. |
| `run.py` | Starts the servers, checks that they give the same answers, and measures them. |
| `requirements.txt` | The versions of the published results. |

Suggestions that make one of the applications faster, or the comparison fairer, are welcome.
