"""Run the frozen benchmark locally, retaining only one temporary condition at a time."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluation.deepfake.catalog import build_catalog, sha256_file, write_catalog
from evaluation.deepfake.evaluate import evaluate_manifest
from evaluation.deepfake.robustness import CONDITIONS, generate_condition
from scripts.download_model import EXPECTED_SHA256

CATALOG_SHA256 = "1986cb3c62dd7da1068f1e391a4ad0b8c9fea3eb4bbe8ec5656bf539c9f806cc"


def run_benchmark(root: Path, checkpoint: Path, *, baseline_only: bool = False) -> None:
    root = root.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("The private benchmark folder must be outside the repository")
    catalog = root / "catalog.csv"
    frames = root / "frames"
    if sha256_file(catalog) != CATALOG_SHA256:
        raise ValueError("Unexpected frozen catalog; use the original unmodified catalog.csv")
    if sha256_file(checkpoint) != EXPECTED_SHA256:
        raise ValueError("Unexpected checkpoint; use the pinned model")

    results = root / "p03-results"
    results.mkdir(exist_ok=True)
    for name in ("baseline",) if baseline_only else ("baseline", *CONDITIONS):
        output = results / name
        summary = output / "aggregate.json"
        if summary.exists():
            saved = json.loads(summary.read_text(encoding="utf-8"))
            if (
                saved.get("condition") != name
                or saved.get("source_catalog_sha256") != CATALOG_SHA256
                or saved["model"]["checkpoint_sha256"] != EXPECTED_SHA256
                or saved["model"]["checkpoint_threshold"] != saved["model"]["evaluation_threshold"]
                or saved["dataset"]["catalog_samples"] != 3500
            ):
                raise ValueError(f"Inconsistent saved results for {name}")
            print(f"{name}: already completed")
            continue
        print(f"Starting {name}", flush=True)
        with TemporaryDirectory(dir=results) as directory:
            manifest, data_root = catalog, frames
            if name != "baseline":
                temporary = Path(directory)
                metadata, count = generate_condition(
                    catalog_path=catalog,
                    data_root=frames,
                    output_root=temporary,
                    condition=name,
                    seed=2205,
                )
                if count != 3500:
                    raise ValueError("Incomplete transformed catalog")
                data_root = temporary / name
                manifest = output / "catalog.csv"
                write_catalog(
                    build_catalog(source_root=data_root, metadata_path=metadata, dataset=name),
                    manifest,
                )
            metrics = evaluate_manifest(
                manifest_path=manifest,
                data_root=data_root,
                checkpoint_path=checkpoint,
                output_dir=output,
                group_by_video=True,
                progress_every=100,
            )
        video = metrics["video_level"]["mean"]
        if (
            metrics["dataset"]["catalog_samples"] != 3500
            or video["evaluated_videos"] + video["videos_without_evaluated_frames"] != 700
            or metrics["model"]["checkpoint_sha256"] != EXPECTED_SHA256
        ):
            raise ValueError("Inconsistent benchmark coverage or model")
        # Keep all per-sample data and machine details private.
        aggregate = {
            "condition": name,
            "source_catalog_sha256": CATALOG_SHA256,
            "git_revision": metrics["environment"]["git_revision"],
            "noise_seed": 2205 if name.startswith("noise-") else None,
            **{
                key: metrics[key]
                for key in (
                    "model",
                    "dataset",
                    "metrics",
                    "metrics_by_manipulation",
                    "video_level",
                    "runtime",
                )
            },
        }
        pending = summary.with_suffix(".tmp")
        pending.write_text(
            json.dumps(aggregate, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        pending.replace(summary)
        print(f"{name}: aggregate ready for review", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-root", required=True, type=Path)
    parser.add_argument(
        "--checkpoint", type=Path, default=Path("models/dual_stream_calibrated.pth")
    )
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()
    run_benchmark(args.private_root, args.checkpoint, baseline_only=args.baseline_only)


if __name__ == "__main__":
    main()
