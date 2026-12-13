# HTTP API

`make serve` starts the service on port 8000 (`uvicorn dataexec.api:app_factory --factory`). It needs
the DABench files (`make data`) and macOS for the execute and grade routes. No route calls a model.

## `GET /health`

```json
{"ok": true, "tables_present": true}
```

## `GET /v1/tasks/{task_id}`

The DABench question with that id. The expected values are not returned, only their names.

```json
{"id": 0, "question": "Calculate the mean fare paid by the passengers.", "constraints": "...",
 "format": "@mean_fare[mean_fare_value] where ...", "file_name": "test_ave.csv", "level": "easy",
 "answer_names": ["mean_fare"]}
```

`404` if the id is unknown or the data has not been downloaded.

## `GET /v1/sandbox/policy`

The limits and the Seatbelt profile a run would get (with `<workdir>` in place of the per-run directory).

## `POST /v1/execute`

Run a script against a task's CSV in a fresh sandbox.

Request:

```json
{"task_id": 0, "code": "import pandas as pd\nprint(pd.read_csv('test_ave.csv').shape)", "wall_s": 60}
```

`code` is at most 100,000 characters; `wall_s` is at most 120.

Response:

```json
{"ran": true, "stdout": "(891, 13)\n", "stderr_tail": "", "exit_code": 0, "killed_by": null,
 "wall_ms": 812.4, "cpu_s": 0.71, "peak_rss_mb": 96.3}
```

`killed_by` is one of `wall_timeout`, `cpu_limit`, `memory_limit`, `disk_limit`, `file_size_limit` or
`null`. A script that tries to reach the network, read outside its directory or start a process gets
`PermissionError` from the kernel and usually exits with code 1.

## `POST /v1/grade`

Run a script and grade it the four deterministic ways.

Request:

```json
{"task_id": 0, "code": "...", "stated": "Final answer: @mean_fare[34.65]"}
```

Response:

```json
{"exec": {"...": "as /v1/execute"},
 "stated": {"mean_fare": "34.65"},
 "printed": {"mean_fare": "34.65"},
 "votes": {"read_string": true, "read_tolerant": true, "exec_string": true, "exec_tolerant": true},
 "detail": {"read_string": {"correct": true, "per_answer": {"mean_fare": true}, "found": {"mean_fare": "34.65"}}}}
```

At most `DX_MAX_SANDBOXES` (default 4) runs execute at the same time; further requests wait.

## `GET /`

The static UI in `ui/`, which reads only `ui/data/`.
