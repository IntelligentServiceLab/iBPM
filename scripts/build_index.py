"""Build the offline Model2Text description and embedding cache.

This is intentionally an explicit command because it may load a local LLaMA
checkpoint and incur embedding-provider costs. The HTTP service never performs
this work during a request.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path


def count_models(dataset_dir: Path) -> int:
    """Count files supported by the LLaMA description generator."""

    return sum(1 for path in dataset_dir.iterdir() if path.suffix == ".gv")


def main() -> None:
    """Validate the dataset and delegate cache construction to the shared pipeline."""

    from dotenv import load_dotenv

    load_dotenv(os.getenv("FLOWSEEK_ENV_FILE", ".env"), override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", default="./datasets/gv")
    parser.add_argument("--cache-dir", default=os.getenv("FLOWSEEK_CACHE_DIR", "./cache"))
    args = parser.parse_args()
    dataset_dir = Path(args.dataset_dir)
    if not dataset_dir.is_dir():
        raise SystemExit(f"Dataset directory does not exist: {dataset_dir}")
    source_ids = {path.name for path in dataset_dir.iterdir() if path.suffix == ".gv"}
    if not source_ids:
        raise SystemExit(f"No .gv process files found in {dataset_dir}")
    print(f"Found {len(source_ids)} supported model files in {dataset_dir}")
    print("Starting the official offline pipeline; this may require LLaMA weights and API keys.")

    from model2text.pipeline import initialize_pipeline

    context = initialize_pipeline(str(dataset_dir), cache_dir=args.cache_dir)
    if context is None:
        raise SystemExit("Index build failed: no process models were indexed")
    indexed_ids = context["retriever"].corpus_ids
    if len(indexed_ids) != len(source_ids) or set(indexed_ids) != source_ids:
        raise SystemExit(
            f"Index build incomplete: indexed {len(indexed_ids)} of {len(source_ids)} .gv files"
        )
    print("Offline cache build completed successfully.")


if __name__ == "__main__":
    main()
