"""Shared construction and cache loading for Model2Text pipelines.

Heavy model/provider imports stay inside the entry functions so importing the
FastAPI application or CLI help does not initialize external dependencies.
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
from typing import Any

DESCRIPTION_CACHE_FILE = "descriptions.json"
EMBEDDING_CACHE_FILE = "embeddings.pt"


def get_cache_paths(
    dataset_dir: str | Path,
    cache_dir: str | Path = "./cache",
    *,
    create: bool = False,
) -> dict[str, Path]:
    """Return the shared cache namespace for a process-model dataset."""

    dataset_name = Path(str(dataset_dir).rstrip("/\\")).name
    cache_subdir = Path(cache_dir) / dataset_name
    if create:
        cache_subdir.mkdir(parents=True, exist_ok=True)
    return {
        "descriptions": cache_subdir / DESCRIPTION_CACHE_FILE,
        "embeddings": cache_subdir / EMBEDDING_CACHE_FILE,
    }


def load_description_cache(cache_path: str | Path) -> dict[str, str] | None:
    path = Path(cache_path)
    if path.exists():
        print(f"  Loading cached descriptions from {path}")
        with path.open("r", encoding="utf-8") as cache_file:
            return json.load(cache_file)
    return None


def save_description_cache(
    cache_path: str | Path, process_data_list: list[dict[str, str]]
) -> None:
    cache_data = {item["id"]: item["text"] for item in process_data_list}
    path = Path(cache_path)
    with path.open("w", encoding="utf-8") as cache_file:
        json.dump(cache_data, cache_file, ensure_ascii=False, indent=2)
    print(f"  Saved descriptions cache to {path}")


def process_bpmn_files(
    bpmn_dir: str | Path,
    generator: Any,
    cache_path: str | Path | None = None,
) -> list[dict[str, str]]:
    """Generate or reuse descriptions for the supported source models."""

    from model2text.narrative_generator import LLaMA3NarrativeGenerator

    directory = str(bpmn_dir)
    process_data_list: list[dict[str, str]] = []
    bpmn_files = glob.glob(os.path.join(directory, "*.bpmn")) + glob.glob(
        os.path.join(directory, "*.gv")
    )
    print(f"Found {len(bpmn_files)} model files (.bpmn/.gv) in {directory}")

    cached_descriptions = load_description_cache(cache_path) if cache_path else None
    if cached_descriptions:
        print(f"  Found {len(cached_descriptions)} cached descriptions")
    new_descriptions: dict[str, str] = {}

    for bpmn_file in bpmn_files:
        file_name = os.path.basename(bpmn_file)
        if cached_descriptions and file_name in cached_descriptions:
            process_data_list.append({"id": file_name, "text": cached_descriptions[file_name]})
            print(f"  Loaded from cache: {file_name}")
            continue

        print(f"\n--- Processing {file_name} ---")
        try:
            if not bpmn_file.endswith(".gv"):
                print(f"  Skipping .bpmn file (LLaMA3 mode only supports .gv): {file_name}")
                continue
            cleaned_dot = LLaMA3NarrativeGenerator.prepare_input(bpmn_file)
            description = generator.generate_narrative(cleaned_dot)
            process_data_list.append({"id": file_name, "text": description})
            new_descriptions[file_name] = description
            print(f"  Generated description for {file_name}")
        except (OSError, RuntimeError, UnicodeError, ValueError) as exc:
            print(f"  Error processing {file_name}: {exc!s}")

    if cache_path and (new_descriptions or not cached_descriptions):
        all_descriptions = cached_descriptions or {}
        all_descriptions.update(new_descriptions)
        save_description_cache(
            cache_path,
            [{"id": key, "text": value} for key, value in all_descriptions.items()],
        )
    return process_data_list


def load_cached_pipeline(
    dataset_dir: str | Path,
    cache_dir: str | Path = "./cache",
    *,
    rerank_enabled: bool = True,
    persist_rewrite_cache: bool = True,
) -> dict[str, Any]:
    """Construct online components and load the prebuilt retrieval cache."""

    from model2text.query_rewriter import QueryRewriter
    from model2text.retriever import SemanticRetriever

    paths = get_cache_paths(dataset_dir, cache_dir)
    embedding_cache = paths["embeddings"]
    if not embedding_cache.exists():
        raise FileNotFoundError(
            f"Embedding cache is missing: {embedding_cache}. Run the offline indexing job first."
        )

    retriever = SemanticRetriever()
    if not retriever.load_index(str(embedding_cache)):
        raise RuntimeError(f"Unable to load embedding cache: {embedding_cache}")

    reranker = None
    if rerank_enabled:
        from model2text.reranker import ProcessReranker

        reranker = ProcessReranker()
    return {"retriever": retriever, "rewriter": QueryRewriter(persist_cache=persist_rewrite_cache), "reranker": reranker}


def initialize_pipeline(
    bpmn_dir: str | Path, cache_dir: str | Path = "./cache"
) -> dict[str, Any] | None:
    """Build or reuse the complete offline description and retrieval cache."""

    from model2text.narrative_generator import LLaMA3NarrativeGenerator
    from model2text.query_rewriter import QueryRewriter
    from model2text.retriever import SemanticRetriever

    cache_paths = get_cache_paths(bpmn_dir, cache_dir, create=True)
    print("=" * 60)
    print("Initializing modules...")
    print("=" * 60)
    generator = LLaMA3NarrativeGenerator()
    retriever = SemanticRetriever()
    rewriter = QueryRewriter()

    print("\n" + "=" * 60)
    print("[Step 1] Processing BPMN files and generating descriptions...")
    print("=" * 60)
    process_data_list = process_bpmn_files(
        bpmn_dir, generator, cache_path=cache_paths["descriptions"]
    )
    if not process_data_list:
        print("No BPMN files processed. Exiting.")
        return None

    print(f"\nSuccessfully processed {len(process_data_list)} BPMN files")
    print("\n" + "=" * 60)
    print("[Step 2] Building retrieval index...")
    print("=" * 60)
    embedding_cache = str(cache_paths["embeddings"])
    if retriever.load_index(embedding_cache, process_data_list):
        print("Loaded retrieval index from cache")
    else:
        retriever.index_documents(process_data_list)
        retriever.save_index(embedding_cache)
        print(f"  Saved retrieval cache to {embedding_cache}")
    return {"retriever": retriever, "rewriter": rewriter}
