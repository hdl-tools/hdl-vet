"""The corpus cache survives a failed rebuild (test helper tests/support/corpus.py).

CC1 When a cached design is stale and `bag generate` fails, the old cache folder and its stamp stay as they were.
    Found on 2026-12-25: a build with an hdl-bag whose schema did not match deleted `.corpus/demo_ss-flat` and then
    failed.
CC2 When `bag generate` succeeds, the old cache is replaced and the stamp is written.
"""

from __future__ import annotations

import json

import pytest

import corpus


def stale_cache(tmp_path):
    spec = tmp_path / "x.ir.yaml"
    spec.write_text("spec", encoding="utf-8")
    cache = tmp_path / "cache"
    old = cache / "x-flat"
    old.mkdir(parents=True)
    (old / "bag_outputs.json").write_text(json.dumps({"filelist": "x.f", "top": "x", "files": {}}), encoding="utf-8")
    stamp = cache / "x-flat.stamp.json"
    stamp.write_text(json.dumps({"bag_version": "old", "spec_sha256": "old"}), encoding="utf-8")
    return corpus.CorpusDesign(id="x-flat", style="flat", spec=spec), cache, old, stamp


def test_a_failed_rebuild_keeps_the_cache(tmp_path, monkeypatch):
    """CC1."""
    design, cache, old, stamp = stale_cache(tmp_path)
    monkeypatch.setattr(corpus, "_bag_version", lambda: "new")

    def fail(*args):
        raise RuntimeError("bag generate failed")

    monkeypatch.setattr(corpus, "_run_bag", fail)
    with pytest.raises(RuntimeError):
        design.build(cache)
    assert (old / "bag_outputs.json").is_file()
    assert json.loads(stamp.read_text(encoding="utf-8")) == {"bag_version": "old", "spec_sha256": "old"}
    assert not list(cache.glob("*.partial"))


def test_a_rebuild_replaces_the_cache(tmp_path, monkeypatch):
    """CC2."""
    design, cache, _old, stamp = stale_cache(tmp_path)
    monkeypatch.setattr(corpus, "_bag_version", lambda: "new")

    def generate(*args):
        out = cache / args[args.index("-o") + 1]
        out.mkdir()
        (out / "bag_outputs.json").write_text(
            json.dumps({"filelist": "y.f", "top": "y", "files": {}}), encoding="utf-8"
        )

    monkeypatch.setattr(corpus, "_run_bag", generate)
    built = design.build(cache)
    assert built.top == "y"
    assert json.loads(stamp.read_text(encoding="utf-8"))["bag_version"] == "new"
