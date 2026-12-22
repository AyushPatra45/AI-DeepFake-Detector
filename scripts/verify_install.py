"""Exercise the installed application with temporary, non-personal test cases."""

import hashlib
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from fastapi.testclient import TestClient

from scripts.create_demo_corpus import DEFAULT_PAYLOAD, generate_corpus


def make_video(path: Path) -> None:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (320, 180))
    if not writer.isOpened():
        raise RuntimeError("OpenCV could not create the MP4 control")
    try:
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        for index in range(1500):
            frame.fill(0)
            frame[:, index % 300 : index % 300 + 20] = 200
            writer.write(frame)
    finally:
        writer.release()


def verify(client: TestClient, path: Path, mime: str) -> None:
    content = path.read_bytes()
    started = perf_counter()
    response = client.post("/api/v1/analyses", files={"file": (path.name, content, mime)})
    response.raise_for_status()
    url = "/api/v1/analyses/" + response.json()["id"]
    job = client.get(url).raise_for_status().json()
    assert job["status"] in {"completed", "partially_completed"}, job["error"]
    result = job["result"]
    assert result["source_sha256"] == hashlib.sha256(content).hexdigest()
    modules = {module["module"]: module for module in result["modules"]}
    for name, module in modules.items():
        if name == "deepfake_detection" and module["status"] == "skipped":
            continue  # No face in these controls, or no model installed in CI.
        assert module["status"] == "completed", module["warnings"]
    forensic = modules["image_forensics"]
    if mime == "video/mp4":
        frames = result["frames"]
        assert len(frames) == 300
        assert frames[0]["timestamp_seconds"] == 0 and frames[-1]["timestamp_seconds"] == 299
    else:
        expected = path.name == "lsb-marker-payload.png"
        assert forensic["findings"]["lsb"]["supported_payload_detected"] is expected
        artifacts = {item["kind"]: item["path"] for item in forensic["artifacts"]}
        assert (
            client.get(artifacts["ela_heatmap"]).raise_for_status().content.startswith(b"\x89PNG")
        )
        if expected:
            assert client.get(artifacts["extracted_payload"]).raise_for_status().content == (
                DEFAULT_PAYLOAD
            )
    history = client.get("/api/v1/analyses").raise_for_status().json()
    assert job["id"] in {entry["id"] for entry in history["jobs"]}
    assert client.get(url + "/report.json").raise_for_status().json()["job"] == job
    pdf = client.get(url + "/report.pdf").raise_for_status().content
    assert pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF")
    print(f"PASS {path.name}: history, JSON, PDF ({perf_counter() - started:.2f}s)")


def main() -> None:
    if not __debug__:
        raise RuntimeError("Run without Python optimization so the checks are enabled")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    print(platform.system(), platform.machine(), platform.python_version(), revision)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        os.environ["APP_DATA_DIR"] = str(root / "runtime")
        os.environ["APP_CODE_VERSION"] = revision
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
        from app.main import app

        generate_corpus(root)
        make_video(root / "five-minutes.mp4")
        with TestClient(app) as client:
            assert client.get("/health").raise_for_status().json()["version"] == revision
            assert "AI-Powered Deepfake" in client.get("/").raise_for_status().text
            verify(client, root / "clean-cover.png", "image/png")
            verify(client, root / "edited-region-quality-88.jpg", "image/jpeg")
            verify(client, root / "lsb-marker-payload.png", "image/png")
            verify(client, root / "five-minutes.mp4", "video/mp4")


if __name__ == "__main__":
    main()
