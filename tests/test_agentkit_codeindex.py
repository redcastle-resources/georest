from georest.agentkit.codeindex import search_code


def test_name_returns_signature_and_doc():
    out = search_code(name="open_cog")
    hit = out["results"][0]
    assert hit["name"] == "open_cog" and "open_cog(" in hit["signature"]
    assert hit["module"] == "georest.cog._source" or hit["module"].startswith("georest.cog")
    assert hit["doc"]


def test_query_words():
    out = search_code(query="stac search")
    assert any(r["qualname"] == "search" and "stac" in r["module"] for r in out["results"])


def test_module_lists_members():
    out = search_code(module="georest.discover")
    assert any(r["name"] == "search" for r in out["results"])


def test_unknown_module_suggests():
    out = search_code(module="georest.discovr")
    assert out["did_you_mean"][0] == "georest.discover"


def test_unknown_name_suggests():
    out = search_code(name="open_cgo")
    assert out["results"] == [] and "open_cog" in out["did_you_mean"]
