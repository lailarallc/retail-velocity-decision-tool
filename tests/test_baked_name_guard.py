"""Baked-view names come from visitor-posted filter values; they must not leave _BAKED_DIR."""

from __future__ import annotations

import data


def test_real_baked_names_still_load():
    assert data._baked_path("expansion__whole_foods__CHP-AS-001") is not None
    assert data._load_baked_json("product_lines")


def test_names_with_path_characters_skip_the_bake():
    for name in ("skus__../../secrets", "skus__..\\x", "a/b", "a.b", "", "x y"):
        assert data._baked_path(name) is None
        assert data._load_baked_json(name) is None
        assert data._load_baked_df(name) is None
