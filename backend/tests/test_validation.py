import json
from contextlib import nullcontext

import pytest

from scripts import validation as kit


def test_guided_study_is_private_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(kit, "PRIVATE", tmp_path)
    monkeypatch.setattr(kit, "isolated_app", lambda revision: nullcontext())

    def run(answers, resume=None):
        values = iter(answers)
        monkeypatch.setattr("builtins.input", lambda prompt: next(values))
        kit.study_session("test", resume)

    run(["n"])
    assert not (tmp_path / "study.json").exists()
    answers = ["y", "", "s", "a", "f", "s", "s", "6", "5", "4", "3", "private", "", "y"]
    run([*answers[:4], "n", *answers[5:]])
    assert not json.loads((tmp_path / "summary.json").read_text())["publishable"]
    run(["y", *answers], "P1")
    with pytest.raises(ValueError, match="complete record"):
        run([], "P1")
    for _ in range(4):
        run(answers)
    run([])
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["publishable"] and "private" not in str(summary)
    assert summary["task_results"]["interpret_result"]["assisted"] == 5
    assert summary["task_results"]["visual_evidence"]["failed"] == 5
    with pytest.raises(ValueError, match="another session"):
        kit.save_study(kit.blank_study(), tmp_path / "study.json", None)


def test_matching_exports_are_required(client, settings, tmp_path, monkeypatch):
    monkeypatch.setattr(kit, "CONTROL", tmp_path / "sample.png")
    digest = kit.control_image()
    result = client.post(
        "/api/v1/analyses", files={"file": ("sample.png", kit.CONTROL.read_bytes(), "image/png")}
    )
    job = "/api/v1/analyses/" + result.json()["id"]
    client.get(job + "/report.json").raise_for_status()
    assert not kit.observed_exports(settings.data_dir, digest, "test-version")
    client.get(job + "/report.pdf").raise_for_status()
    assert kit.observed_exports(settings.data_dir, digest, "test-version")
    assert not kit.observed_exports(settings.data_dir, digest, "different")
    assert not kit.observed_inference(settings.data_dir, digest, "test-version")


def test_laptop_requires_machine_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr(kit, "PRIVATE", tmp_path)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    kit.laptop("test", "digest")
    assert not list(tmp_path.iterdir())
