"""Failures a person can meet on a real workstation are said plainly: no 500s, no paths, no developer messages."""

from __future__ import annotations

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.http import build_app

from .test_lab_api import _git, _turns, lab  # noqa: F401
from .test_materials import PNG, upload


def test_a_material_whose_bytes_are_gone_is_a_plain_404(lab):
    card = upload(lab, PNG, "board.png", "image/png")
    lab.app.ledger.content.path_of(lab.app.ledger.get(card["id"]).content_hash).unlink()
    response = lab.client.get(f"/v1/materials/{card['id']}/content")
    assert response.status_code == 404
    assert response.json()["detail"] == "That file is missing from this workstation's store."
    assert "/" not in response.json()["detail"].replace("workstation's", "")


def test_an_unknown_route_is_a_plain_404(tmp_path):
    client = TestClient(build_app(VerdellApp(tmp_path / "verdell").product))
    response = client.get("/v1/not-a-thing")
    assert response.status_code == 404 and response.json() == {"detail": "There is nothing here."}


def _tiny(tmp_path):
    import subprocess
    folder = tmp_path / "Projects" / "tiny"
    folder.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    (folder / "a.py").write_text("x = 1\n")
    app = VerdellApp(tmp_path / "verdell")
    client = TestClient(build_app(app.product), raise_server_exceptions=False)
    project_id = client.post("/v1/lab/projects", json={"folder": str(folder)}).json()["id"]
    return app, client, project_id


def test_lab_work_with_no_model_set_up_says_so_without_route_internals(tmp_path):
    app, client, project_id = _tiny(tmp_path)  # a fresh install: no provider connected
    response = client.post(f"/v1/lab/projects/{project_id}/turns", json={"text": "Add a subtract function"})
    assert response.status_code == 409
    assert response.json()["detail"] == "No model is configured for this work."
    turn = client.get(f"/v1/lab/projects/{project_id}/thread").json()["turns"][-1]
    assert turn["state"] == "failed" and "route '" not in str(turn)


def test_work_asked_for_before_the_runtime_runs_is_a_503_in_plain_words(tmp_path):
    from verdell.runtime.hermes_backend import RuntimeNotRunning
    app, client, project_id = _tiny(tmp_path)

    def not_running(*_, **__):
        raise RuntimeNotRunning("configure() the backend before starting executions")
    app.work._launch = not_running
    response = client.post(f"/v1/lab/projects/{project_id}/turns", json={"text": "Add a subtract function"})
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "Verdell's workers are not running right now. Restart Verdell, then try again."
    turn = client.get(f"/v1/lab/projects/{project_id}/thread").json()["turns"][-1]
    assert turn["state"] == "failed"
    assert "configure()" not in str(turn) and "Hermes" not in str(turn)
