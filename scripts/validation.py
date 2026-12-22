"""Guide a real usability session or a fresh-computer acceptance check."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.request import urlopen

from evaluation.usability.study import (
    PARTICIPANT_IDS,
    RATINGS,
    TASKS,
    blank_study,
    summarize_study,
    validate_study,
    write_json,
)
from scripts.create_demo_corpus import DEFAULT_PAYLOAD, generate_corpus
from scripts.download_model import EXPECTED_SHA256

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "evaluation/usability/generated"
MODEL = ROOT / "models/dual_stream_calibrated.pth"
CONTROL = ROOT / "demo/generated/validation/sample.png"
TASK_LABELS = (
    "Upload sample.png and start analysis",
    "Explain the findings and why a face score may be unavailable",
    "Find visual evidence and explain its limitations",
    "Reopen the same case from history",
    "Download a JSON or PDF report",
)
RATING_LABELS = ("Ease of upload", "Clarity of results", "Clarity of evidence limitations")
OUTCOMES = {"s": "success", "a": "assisted", "f": "failed", "n": "not_run"}


def ask(prompt: str, options: str) -> str:
    while True:
        answer = input(prompt + " ").strip().lower()
        if answer in set(options):
            return answer
        print("Enter one of:", ", ".join(options))


def confirm(prompt: str) -> bool:
    return ask(prompt + " [y/n]", "yn") == "y"


def control_image() -> str:
    # Keep the participant-facing filename neutral; never overwrite a custom corpus.
    with tempfile.TemporaryDirectory() as folder:
        generate_corpus(Path(folder))
        content = (Path(folder) / "lsb-marker-payload.png").read_bytes()
    CONTROL.parent.mkdir(parents=True, exist_ok=True)
    if CONTROL.exists() and CONTROL.read_bytes() != content:
        raise ValueError("Move the existing validation/sample.png aside before regenerating it")
    if not CONTROL.exists():
        CONTROL.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


@contextmanager
def isolated_app(revision: str):
    # Run the actual launcher in a child so each session has its own app and database.
    with tempfile.TemporaryDirectory() as folder:
        runtime = Path(folder)
        env = dict(
            os.environ,
            APP_DATA_DIR=folder,
            APP_CODE_VERSION=revision,
            APP_MODEL_PATH=str(MODEL),
            APP_DEEPFAKE_VALIDATED="false",
        )
        with subprocess.Popen(
            [sys.executable, "scripts/run_local.py"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                url = process.stdout.readline().strip().removeprefix("Forensic workspace: ")
                if not url.startswith("http://127.0.0.1:"):
                    raise RuntimeError("Could not start the local workspace")
                for _ in range(300):
                    if process.poll() is not None:
                        raise RuntimeError("Local server exited during startup")
                    try:
                        with urlopen(url + "/health", timeout=1) as response:
                            if json.load(response)["version"] == revision:
                                break
                    except OSError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("Local workspace did not become ready")
                print(f"Open {url} in a fresh private browser window.\nSample: {CONTROL}")
                yield runtime, url
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()


def collect(participant: dict) -> dict:
    print("s = completed alone, a = needed help, f = attempted but failed, n = not run")
    record = {"id": participant["id"], "tasks": {}, "ratings": {}}
    for task, label in zip(TASKS, TASK_LABELS, strict=True):
        record["tasks"][task] = OUTCOMES[ask(label + " [s/a/f/n]", "safn")]
    print("Ask the volunteer for ratings: 1 = very difficult/unclear, 5 = very easy/clear.")
    for rating, label in zip(RATINGS, RATING_LABELS, strict=True):
        value = ask(label + " [1-5 or n for no response]", "12345n")
        record["ratings"][rating] = None if value == "n" else int(value)
    print("No names or personal details. Leave blank for no response.")
    for key, label in (
        ("most_confusing", "Most confusing part"),
        ("recommended_change", "One suggested improvement"),
    ):
        while True:
            answer = input(label + ": ").strip()
            if len(answer) <= 500:
                record[key] = answer
                break
            print("Use at most 500 characters.")
    return record


def save_study(study: dict, path: Path, previous: bytes | None) -> None:
    validate_study(study)
    if (path.read_bytes() if path.exists() else None) != previous:
        raise ValueError("Study changed in another session. No observations were overwritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    with pending.open("x", encoding="utf-8") as output:
        json.dump(study, output, indent=2)
    pending.replace(path)
    summary = summarize_study(study)
    write_json(path.with_name("summary.json"), summary)
    print(f"Saved. Complete records: {summary['completed_participants']}/5.")


def study_session(revision: str, resume: str | None) -> None:
    path = PRIVATE / "study.json"
    previous = path.read_bytes() if path.exists() else None
    study = json.loads(previous) if previous is not None else blank_study()
    validate_study(study)
    for index, person in enumerate(study["participants"]):
        if resume is None and person == blank_study()["participants"][index]:
            break
        if person["id"] == resume:
            if "not_run" not in person["tasks"].values() and None not in person["ratings"].values():
                raise ValueError("This participant already has a complete record")
            if not confirm("Replace this incomplete entry with the same volunteer's responses?"):
                return
            break
    else:
        print("No unused slots. For an incomplete entry use study --resume P1 (or P2-P5).")
        return
    print(f"Volunteer {person['id']}. Participation is optional. Stop at any time.")
    if not confirm("Has this volunteer agreed to anonymous observation and feedback?"):
        return
    print(*TASK_LABELS, sep="\n")
    with isolated_app(revision):
        input("After the tasks, close the private window and press Enter here. ")
    entry = collect(person)
    print("Tasks:", *entry["tasks"].values(), "\nRatings:", *entry["ratings"].values())
    if confirm("Save these observed answers?"):
        study["participants"][index] = entry
        study["study_date"] = study["study_date"] or date.today().isoformat()
        save_study(study, path, previous)


def observed_exports(runtime: Path, control_hash: str, revision: str) -> bool:
    for report in (runtime / "reports").glob("*.json"):
        pdf = report.with_suffix(".pdf")
        if not pdf.is_file() or not pdf.read_bytes().startswith(b"%PDF"):
            continue
        job = json.loads(report.read_text(encoding="utf-8"))["job"]
        result = job["result"]
        if (
            job["id"] != report.stem
            or job["sha256"] != control_hash
            or result["code_version"] != revision
        ):
            continue
        for module in result["modules"]:
            if (
                module["module"] == "image_forensics"
                and module["status"] == "completed"
                and module["findings"]["lsb"]["ascii_preview"] == DEFAULT_PAYLOAD.decode()
            ):
                return True
    return False


def observed_inference(runtime: Path, control_hash: str, revision: str) -> bool:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.storage import JobRepository

    for job in JobRepository(runtime / "forensics.sqlite3").list():
        if job.sha256 == control_hash or job.media_type.is_video or job.result is None:
            continue
        if job.result.code_version != revision:
            continue
        for module in job.result.modules:
            if (
                module.module == "deepfake_detection"
                and module.status == "completed"
                and module.settings.get("checkpoint_sha256") == EXPECTED_SHA256
                and module.findings.get("deepfake_probability") is not None
            ):
                return True
    return False


def laptop(revision: str, digest: str) -> None:
    if not confirm("Is this a fresh clone and virtual environment on a second physical computer?"):
        print("No second-machine result recorded.")
        return
    if subprocess.check_output(["git", "status", "--porcelain"]):
        raise ValueError("Use a clean checkout for the second-machine test")
    for args in (["-m", "pytest"], ["-m", "scripts.verify_install"]):
        subprocess.run([sys.executable, *args], check=True)
    print("Analyse sample.png. Reopen it in Case history. Download and open JSON and PDF.")
    print("Then analyse one permitted real frontal photo locally. Do not send the photo.")
    with isolated_app(revision) as (runtime, _):
        input("When finished, close the private window and press Enter here. ")
        exports = observed_exports(runtime, digest, revision)
        face = observed_inference(runtime, digest, revision)
    print(f"Control exports verified: {exports}. Separate face inference verified: {face}.")
    observations = {
        "history_reopened": confirm("Did you reopen the sample from Case history?"),
        "json_opened": confirm("Did the sample JSON open correctly?"),
        "pdf_opened": confirm("Was the sample PDF readable?"),
        "real_photo_score": confirm("Did the permitted real photo return a face score?"),
    }
    evidence = {
        "revision": revision,
        "os": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "fresh_second_machine_attested": True,
        "pytest": "passed",
        "synthetic_checks": "passed",
        "control_exports_verified": exports,
        "face_inference_verified": face,
        "observer_answers": observations,
        "passed": exports and face and all(observations.values()),
    }
    PRIVATE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    output = PRIVATE / f"laptop-{stamp}.json"
    write_json(output, evidence)
    print("PASS" if evidence["passed"] else "INCOMPLETE", output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    study = commands.add_parser("study")
    study.add_argument("--resume", choices=PARTICIPANT_IDS)
    commands.add_parser("laptop")
    args = parser.parse_args()
    os.chdir(ROOT)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if not MODEL.is_file():
        parser.error("Install the verified checkpoint with python scripts/download_model.py")
    with MODEL.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    if checksum != EXPECTED_SHA256:
        parser.error("Install the verified checkpoint with python scripts/download_model.py")
    digest = control_image()
    if args.mode == "study":
        study_session(revision, args.resume)
    else:
        laptop(revision, digest)


if __name__ == "__main__":
    main()
