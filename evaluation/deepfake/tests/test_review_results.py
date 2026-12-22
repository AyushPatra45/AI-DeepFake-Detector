import json
from zipfile import ZipFile

import pytest

from evaluation.deepfake import review_results as review
from evaluation.deepfake.metrics import binary_metrics
from evaluation.deepfake.video_metrics import video_level_metrics


@pytest.fixture(scope="module")
def example():
    families = ("original", *review.MANIPULATIONS)
    rows = [
        {
            "label": int(family != "original"),
            "score": 0.4,
            "manipulation": family,
            "status": "evaluated",
            "path": f"{family}/{idx // 5}/{idx}.png",
        }
        for family in families
        for idx in range(700)
    ]
    return {
        "git_revision": "a" * 40,
        "source_catalog_sha256": review.CATALOG_SHA256,
        "model": {
            "checkpoint_sha256": review.EXPECTED_SHA256,
            "checkpoint_threshold": 0.01,
            "evaluation_threshold": 0.01,
            "calibration_temperature": 1.4788347482681274,
        },
        "dataset": {
            "manifest_sha256": review.CATALOG_SHA256,
            "catalog_samples": 3500,
            "evaluated_samples": 3500,
            "read_errors": 0,
            "no_face_samples": 0,
            "samples_by_manipulation": dict.fromkeys(families, 700),
            "failures_by_manipulation": {k: {"no_face": 0, "read_error": 0} for k in families},
        },
        "metrics": binary_metrics([r["label"] for r in rows], [0.4] * 3500, threshold=0.01),
        "metrics_by_manipulation": {
            k: binary_metrics([0] * 700 + [1] * 700, [0.4] * 1400, threshold=0.01)
            for k in review.MANIPULATIONS
        },
        "video_level": video_level_metrics(rows, threshold=0.01),
    }


def test_review_baseline_and_zip(tmp_path, example):
    single = tmp_path / "aggregate.json"
    single.write_text(json.dumps(dict(example, condition="baseline", noise_seed=None)))
    assert len(review.read_reports(single)) == 1
    bundle = tmp_path / "results.zip"
    with ZipFile(bundle, "w") as archive:
        for name in reversed(review.RUNS):
            seed = 2205 if name.startswith("noise-") else None
            archive.writestr(
                f"{name}/aggregate.json", json.dumps(dict(example, condition=name, noise_seed=seed))
            )
    reports = review.read_reports(bundle)
    assert [r["condition"] for r in reports] == list(review.RUNS)
    assert "700/700" in review.render(reports)
    with ZipFile(bundle, "w") as archive:
        archive.write(single, "aggregate.json")
    with pytest.raises(ValueError, match="twelve"):
        review.read_reports(bundle)


@pytest.mark.parametrize(
    ("key", "field", "value"),
    [
        ("model", "evaluation_threshold", 0.99),
        ("dataset", "read_errors", 3),
        ("metrics", "accuracy", 0.99),
        ("metrics", "roc_auc", float("nan")),
    ],
)
def test_review_rejects_bad_results(example, key, field, value):
    report = dict(example, condition="baseline", noise_seed=None)
    report[key] = {**report[key], field: value}
    with pytest.raises(ValueError):
        review.check_report(report)
