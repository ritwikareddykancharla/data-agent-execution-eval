from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dataexec import api as api_mod

from ..conftest import BUGGY, GOOD, macos_only


@pytest.fixture
def client(monkeypatch, toy_task, tables):
    monkeypatch.setattr(api_mod, "_tasks", lambda: {toy_task.id: toy_task})
    monkeypatch.setattr(api_mod, "TABLES", tables)
    import dataexec.evaluate as ev

    orig = ev.execute_final
    monkeypatch.setattr(api_mod, "execute_final", lambda t, c, sb: orig(t, c, sb, tables))
    return TestClient(api_mod.app_factory())


def test_health_and_task(client):
    assert client.get("/health").json()["ok"]
    t = client.get("/v1/tasks/1").json()
    assert t["answer_names"] == ["mean_fare"]
    assert client.get("/v1/tasks/999").status_code == 404


@macos_only
def test_grade_disagreement(client):
    req = {"task_id": 1, "code": BUGGY, "stated": "Final answer: @mean_fare[30.10]"}
    r = client.post("/v1/grade", json=req)
    body = r.json()
    assert body["votes"]["read_string"] is True
    assert body["votes"]["exec_string"] is False
    assert body["exec"]["exit_code"] == 1


@macos_only
def test_execute(client):
    body = client.post("/v1/execute", json={"task_id": 1, "code": GOOD}).json()
    assert body["stdout"].strip() == "@mean_fare[30.10]" and body["exit_code"] == 0
    pol = client.get("/v1/sandbox/policy").json()
    assert "(deny default)" in pol["profile"]
