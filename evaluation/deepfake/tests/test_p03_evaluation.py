from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
import pytest

from evaluation.deepfake import p03
from evaluation.deepfake.catalog import CatalogRecord, build_catalog, sha256_file, write_catalog
from evaluation.deepfake.metrics import binary_metrics
from evaluation.deepfake.robustness import CONDITIONS, generate_condition, transform_image
from evaluation.deepfake.video_metrics import (
    build_video_records,
    fixed_frame_indexes,
    read_official_pairs,
    video_level_metrics,
)
from scripts import download_model


def test_fixed_frame_indexes_are_five_deterministic_interior_positions() -> None:
    assert fixed_frame_indexes(60) == (10, 20, 30, 40, 50)
    assert fixed_frame_indexes(5) == (0, 1, 2, 3, 4)


def test_official_pair_expands_to_approved_video_families() -> None:
    pairs = [(f"{index:03d}", f"{index + 70:03d}") for index in range(70)]
    records = build_video_records(pairs)

    assert len(records) == 700
    assert sum(record.label == "real" for record in records) == 140
    assert sum(record.manipulation == "Deepfakes" for record in records) == 140
    assert {record.manipulation for record in records} == {
        "original",
        "Deepfakes",
        "Face2Face",
        "FaceSwap",
        "NeuralTextures",
    }
    assert all("c23/videos" in record.relative_path for record in records)


def test_gaussian_noise_is_reproducible_and_sample_specific() -> None:
    image = np.full((8, 8, 3), 127, dtype=np.uint8)
    first = transform_image(image, condition="noise-5", sample_id="a", seed=2205)
    repeated = transform_image(image, condition="noise-5", sample_id="a", seed=2205)
    other = transform_image(image, condition="noise-5", sample_id="b", seed=2205)

    assert np.array_equal(first, repeated)
    assert not np.array_equal(first, other)


def test_resize_degradation_preserves_image_shape() -> None:
    image = np.arange(12 * 16 * 3, dtype=np.uint8).reshape((12, 16, 3))
    transformed = transform_image(image, condition="resize-50", sample_id="sample")

    assert transformed.shape == image.shape


def test_video_level_metrics_group_frames_before_scoring() -> None:
    rows = [
        {
            "path": "original/001/frame_1.png",
            "label": 0,
            "manipulation": "original",
            "status": "evaluated",
            "score": 0.1,
        },
        {
            "path": "original/001/frame_2.png",
            "label": 0,
            "manipulation": "original",
            "status": "evaluated",
            "score": 0.2,
        },
        {
            "path": "Deepfakes/001_002/frame_1.png",
            "label": 1,
            "manipulation": "Deepfakes",
            "status": "evaluated",
            "score": 0.8,
        },
        {
            "path": "Deepfakes/001_002/frame_2.png",
            "label": 1,
            "manipulation": "Deepfakes",
            "status": "no_face",
            "score": "",
        },
    ]

    results = video_level_metrics(rows, threshold=0.5)

    assert results["mean"]["evaluated_videos"] == 2
    assert results["mean"]["metrics"]["accuracy"] == 1
    assert results["mean"]["metrics_by_manipulation"]["Deepfakes"]["roc_auc"] == 1


def test_wrong_split_and_wrong_catalog_are_rejected(tmp_path: Path) -> None:
    split = tmp_path / "test.json"
    split.write_text(json.dumps([[f"{i:03}", f"{i + 70:03}"] for i in range(70)]))
    with pytest.raises(ValueError, match="frozen official"):
        read_official_pairs(split)
    (tmp_path / "catalog.csv").write_text("wrong")
    with pytest.raises(ValueError, match="Unexpected frozen catalog"):
        p03.run_benchmark(tmp_path, tmp_path / "unused")


def test_no_true_positives_is_zero_f1_when_positives_exist() -> None:
    assert binary_metrics([1, 0], [0.1, 0.1], threshold=0.5)["f1"] == 0


def test_baseline_writes_only_aggregates_and_resumes(tmp_path: Path, monkeypatch) -> None:
    catalog = tmp_path / "catalog.csv"
    catalog.write_bytes(b"controlled catalog")
    model = tmp_path / "model.pth"
    model.write_bytes(b"controlled checkpoint")
    monkeypatch.setattr(p03, "CATALOG_SHA256", sha256_file(catalog))
    monkeypatch.setattr(p03, "EXPECTED_SHA256", sha256_file(model))
    calls = []

    def fake_eval(**kwargs):
        calls.append(kwargs)
        kwargs["output_dir"].mkdir()
        return {
            "environment": {"git_revision": "test", "platform": "private-machine"},
            "dataset": {"catalog_samples": 3500},
            "model": {
                "checkpoint_sha256": sha256_file(model),
                "checkpoint_threshold": 0.5,
                "evaluation_threshold": 0.5,
            },
            "video_level": {
                "mean": {"evaluated_videos": 675, "videos_without_evaluated_frames": 25}
            },
            "metrics": {},
            "metrics_by_manipulation": {},
            "runtime": {},
        }

    monkeypatch.setattr(p03, "evaluate_manifest", fake_eval)
    for _ in range(2):
        p03.run_benchmark(tmp_path, model, baseline_only=True)
    assert len(calls) == 1 and calls[0]["group_by_video"]
    summary = (tmp_path / "p03-results/baseline/aggregate.json").read_text()
    assert "private-machine" not in summary and str(tmp_path) not in summary
    assert json.loads(summary)["condition"] == "baseline"


@pytest.mark.parametrize("condition", CONDITIONS)
def test_degraded_frames_keep_distinct_video_groups(tmp_path: Path, condition: str) -> None:
    records = []
    root = tmp_path / "frames"
    for index, video in enumerate(("001", "001", "002", "002")):
        relative = f"original/{video}/frame_{index}.png"
        frame = root / relative
        frame.parent.mkdir(parents=True, exist_ok=True)
        assert cv2.imwrite(str(frame), np.full((16, 16, 3), index * 50, dtype=np.uint8))
        records.append(
            CatalogRecord(
                str(index), relative, 0, (video,), video, "test", "original", sha256_file(frame)
            )
        )
    catalog = tmp_path / "catalog.csv"
    write_catalog(records, catalog)
    output = tmp_path / "output"
    metadata, count = generate_condition(
        catalog_path=catalog, data_root=root, output_root=output, condition=condition, seed=2205
    )
    transformed = build_catalog(
        source_root=output / condition, metadata_path=metadata, dataset=condition
    )
    assert count == 4
    assert [r.path for r in transformed] == [r.path for r in records]
    rows = [dict(r.as_row(), score=0.1, status="evaluated") for r in transformed]
    assert video_level_metrics(rows, threshold=0.5)["mean"]["evaluated_videos"] == 2
    frame.unlink()
    with pytest.raises(ValueError, match="Missing or changed"):
        generate_condition(
            catalog_path=catalog, data_root=root, output_root=output, condition=condition, seed=2205
        )


def test_bad_download_preserves_installed_model(tmp_path: Path, monkeypatch) -> None:
    checkpoint = tmp_path / "model.pth"
    checkpoint.write_bytes(b"installed")
    monkeypatch.setattr(download_model.urllib.request, "urlopen", lambda *a, **kw: BytesIO(b"x"))
    with pytest.raises(ValueError, match="checksum mismatch"):
        download_model.download(checkpoint)
    assert checkpoint.read_bytes() == b"installed"
    assert not (tmp_path / "model.pth.part").exists()


def test_checkpoint_download_is_pinned_to_the_approved_immutable_revision() -> None:
    assert download_model.MODEL_REVISION == "db138ed0a70e96b087c155912cc1d306d9a97eec"
    assert download_model.MODEL_REVISION in download_model.MODEL_URL
    assert download_model.EXPECTED_SHA256 == (
        "c5c2002b5ef6c7ee0c542d7d203e16386dc641b685859d8a58ac883b52c8e4c9"
    )
