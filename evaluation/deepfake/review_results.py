"""Check P-03 aggregate consistency and print a review table without unpacking a ZIP."""

import argparse
import json
import math
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from evaluation.deepfake.p03 import CATALOG_SHA256, CONDITIONS, EXPECTED_SHA256
from evaluation.deepfake.video_metrics import AGGREGATIONS, MANIPULATIONS

RUNS = ("baseline", *CONDITIONS)
MAX_REPORT = 1_000_000


def require(valid: bool, message: str) -> None:
    if not valid:
        raise ValueError(message)


def count(value: int) -> int:
    require(type(value) is int and value >= 0, "Invalid count")
    return value


def check_metrics(metrics: dict, samples: int, threshold: float) -> int:
    require(metrics["threshold"] == threshold, "Threshold changed")
    require(count(metrics["samples"]) == samples > 0, "Sample count mismatch")
    matrix = metrics["confusion_matrix"]
    tn, fp, fn, tp = (
        count(matrix[key])
        for key in ("true_negative", "false_positive", "false_negative", "true_positive")
    )
    require(tn + fp + fn + tp == samples, "Confusion counts do not add up")
    for metric, numerator, denominator in (
        ("accuracy", tn + tp, samples),
        ("precision", tp, tp + fp),
        ("recall", tp, tp + fn),
        ("specificity", tn, tn + fp),
        ("f1", 2 * tp, 2 * tp + fp + fn),
    ):
        actual = metrics[metric]
        valid = (
            type(actual) in (float, int) and math.isclose(actual, numerator / denominator)
            if denominator
            else actual is None
        )
        require(valid, f"Inconsistent {metric}")
    for metric in ("brier_score", "expected_calibration_error_10_bins", "roc_auc"):
        value = metrics[metric]
        if metric == "roc_auc" and (tn + fp == 0 or fn + tp == 0):
            require(value is None, "Single-class ROC-AUC must be undefined")
        else:
            require(type(value) in (float, int) and 0 <= value <= 1, f"Invalid {metric}")
    return tn + fp


def check_report(report: dict) -> None:
    name = report["condition"]
    require(name in RUNS, "Unexpected condition")
    require(report["source_catalog_sha256"] == CATALOG_SHA256, "Unexpected source catalog")
    require(re.fullmatch("[0-9a-f]{40}", report["git_revision"]) is not None, "Missing revision")
    seed = 2205 if name.startswith("noise-") else None
    require(report["noise_seed"] == seed, "Unexpected noise seed")
    model = report["model"]
    require(model["checkpoint_sha256"] == EXPECTED_SHA256, "Unexpected checkpoint")
    require(model["calibration_temperature"] == 1.4788347482681274, "Calibration changed")
    threshold = model["checkpoint_threshold"]
    require(threshold == model["evaluation_threshold"] == 0.01, "Unexpected checkpoint threshold")
    data = report["dataset"]
    require(data["catalog_samples"] == 3500, "Expected 3,500 frames")
    if name == "baseline":
        require(data["manifest_sha256"] == CATALOG_SHA256, "Unexpected baseline manifest")
    expected = dict.fromkeys(("original", *MANIPULATIONS), 700)
    require(data["samples_by_manipulation"] == expected, "Incorrect family counts")
    failures = data["failures_by_manipulation"]
    require(failures.keys() == expected.keys(), "Missing failure breakdown")
    for kind, key in (("read_error", "read_errors"), ("no_face", "no_face_samples")):
        total = sum(count(row[kind]) for row in failures.values())
        require(total == count(data[key]), "Failure count mismatch")
    n = count(data["evaluated_samples"])
    require(n + data["read_errors"] + data["no_face_samples"] == 3500, "Frame total mismatch")
    real = check_metrics(report["metrics"], n, threshold)
    remaining = {k: 700 - v["read_error"] - v["no_face"] for k, v in failures.items()}
    require(real == remaining.pop("original"), "Real frame count mismatch")
    for family, frames in remaining.items():
        require(frames >= 0, "Impossible failure total")
        if frames:
            metrics = report["metrics_by_manipulation"][family]
            require(check_metrics(metrics, real + frames, threshold) == real, "Family mismatch")
    coverage = set()
    for method in AGGREGATIONS:
        video = report["video_level"][method]
        videos = count(video["evaluated_videos"])
        missing = count(video["videos_without_evaluated_frames"])
        require(videos + missing == 700 and videos <= n <= videos * 5, "Video total mismatch")
        originals = check_metrics(video["metrics"], videos, threshold)
        require(originals <= real <= originals * 5 and originals <= 140, "Real video mismatch")
        fake_videos = videos - originals
        require(fake_videos <= n - real <= fake_videos * 5, "Fake video mismatch")
        breakdown = video["metrics_by_manipulation"]
        require(set(breakdown) == {k for k, v in remaining.items() if v}, "Missing video family")
        accounted = 0
        for family, family_metrics in breakdown.items():
            size = count(family_metrics["samples"])
            require(
                check_metrics(family_metrics, size, threshold) == originals, "Video family mismatch"
            )
            clips = size - originals
            require(clips <= 140 and clips <= remaining[family] <= 5 * clips, "Video family size")
            accounted += clips
        require(accounted == fake_videos, "Inconsistent family totals")
        coverage.add((videos, originals))
    require(len(coverage) == 1, "Video methods disagree on coverage")


def read_reports(path: Path) -> list[dict]:
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
            require(len(files) == len(RUNS), "Expected exactly twelve JSON reports")
            reports = []
            for item in files:
                require(
                    item.filename.lower().endswith(".json") and item.file_size <= MAX_REPORT,
                    "Unexpected file or size in ZIP",
                )
                reports.append(json.loads(archive.read(item).decode("utf-8-sig")))
        expected = RUNS
    else:
        require(path.stat().st_size <= MAX_REPORT, "Oversized baseline file")
        reports = [json.loads(path.read_text(encoding="utf-8-sig"))]
        expected = ("baseline",)
    for report in reports:
        check_report(report)
    keyed = {report["condition"]: report for report in reports}
    require(set(keyed) == set(expected), "Duplicate or missing condition")
    for report in reports:
        require(report["git_revision"] == keyed["baseline"]["git_revision"], "Mixed revisions")
        require(report["model"] == keyed["baseline"]["model"], "Model settings changed")
    return [keyed[name] for name in expected]


def render(reports: list[dict]) -> str:
    rows = [
        f"Revision: {reports[0]['git_revision']}. Check against the approved run before use.",
        "Consistency checks only. Scores exclude failures; compare coverage as well as accuracy.",
        "Video methods use the same five selected frame positions, not the app's full timeline.",
        "",
        "| Condition | Unit | Scored | Accuracy | Precision | Recall | Specificity | F1 | AUC |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for report in reports:
        levels = {"frames": report["metrics"]}
        levels.update({k: report["video_level"][k]["metrics"] for k in AGGREGATIONS})
        for unit, metrics in levels.items():
            scores = [
                metrics[k]
                for k in ("accuracy", "precision", "recall", "specificity", "f1", "roc_auc")
            ]
            values = " | ".join("n/a" if x is None else f"{x:.4f}" for x in scores)
            total = 3500 if unit == "frames" else 700
            rows.append(
                f"| {report['condition']} | {unit} | {metrics['samples']}/{total} | {values} |"
            )
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Baseline aggregate.json or complete ZIP")
    args = parser.parse_args()
    try:
        print(render(read_reports(args.file)))
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(f"Cannot validate reports: {exc}")


if __name__ == "__main__":
    main()
