"""Focused offline failure boundaries for legacy cache packaging."""
import json
import os
from pathlib import Path

import numpy as np
import pytest
import torch

from app.services.baseline_assets import CONFIG, load_vectors, validate_index, verify_bundle
from scripts.package_baseline import combine, write_bundle


def fixture_part():
    vector = np.ones((1, 3072), dtype=np.float32)
    return ({"a.gv": b"digraph G { a -> b }"}, {"a.gv": "Process A"},
            {**CONFIG, "ids": ["a.gv"], "texts": ["Process A"], "dense_embeddings": vector},
            {"a.gv": {"input_group": "test", "input_row": 0}})


@pytest.mark.parametrize("defect", ["missing", "text", "model", "shape", "nonfinite", "zero", "duplicate_id"])
def test_reject_invalid_cache(defect):
    s, d, x, _ = fixture_part()
    if defect == "missing":
        s.clear()
    elif defect == "text":
        x["texts"] = ["different"]
    elif defect == "model":
        x["model_name"] = "other"
    elif defect == "shape":
        x["dense_embeddings"] = np.ones((1, 10), dtype=np.float32)
    elif defect == "nonfinite":
        x["dense_embeddings"][0, 0] = np.nan
    elif defect == "zero":
        x["dense_embeddings"][:] = 0
    else:
        x["ids"] *= 2
    with pytest.raises(ValueError):
        validate_index(s, d, x)


def test_id_collision():
    with pytest.raises(ValueError, match="ID collision"):
        combine([fixture_part(), fixture_part()])


def test_distinct_ids_with_duplicate_content_are_rejected():
    s, d, x, _ = fixture_part()
    second = ({"b.gv": s["a.gv"]}, {"b.gv": d["a.gv"]},
              {**x, "ids": ["b.gv"]}, {"b.gv": {"input_group": "second"}})
    with pytest.raises(ValueError, match="Duplicate source content"):
        combine([fixture_part(), second])


def test_merge_preserves_input_row_order_and_values():
    _, _, x, _ = fixture_part()
    second = ({"b.gv": b"digraph G { b -> c }"}, {"b.gv": "Process B"},
              {**x, "ids": ["b.gv"], "texts": ["Process B"], "dense_embeddings": x["dense_embeddings"] * 2},
              {"b.gv": {"input_group": "second"}})
    _, descriptions, index, _ = combine([second, fixture_part()])
    assert index["ids"] == ["b.gv", "a.gv"]
    assert index["texts"] == [descriptions[key] for key in index["ids"]]
    assert np.array_equal(index["dense_embeddings"][0], second[2]["dense_embeddings"][0])
    assert np.array_equal(index["dense_embeddings"][1], x["dense_embeddings"][0])


def test_bundle_roundtrip_and_tamper(tmp_path):
    root = tmp_path / "bundle"
    write_bundle(root, fixture_part(), {})
    assert verify_bundle(root, 1)["status"] == "passed"
    raw = (root / "cache/dataset/embeddings.pt").read_bytes()
    assert np.array_equal(load_vectors(raw)["dense_embeddings"], fixture_part()[2]["dense_embeddings"])
    (root / "dataset/a.gv").unlink()
    with pytest.raises(ValueError):
        verify_bundle(root, 1)



def test_reject_manifest_and_cache_corruption(tmp_path):
    root = tmp_path / "bundle"
    write_bundle(root, fixture_part(), {})
    path = root / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["items"][0]["vector_row"] = 8
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Manifest row"):
        verify_bundle(root, 1)
    (root / "cache/dataset/embeddings.pt").write_bytes(b"bad")
    with pytest.raises(ValueError, match="Cache checksum"):
        verify_bundle(root, 1)


def test_no_arbitrary_pickle_globals(tmp_path):
    path = tmp_path / "unsafe.pt"
    torch.save({"bad": Path}, path)
    with pytest.raises(Exception, match="Weights only load failed"):
        load_vectors(path.read_bytes())


