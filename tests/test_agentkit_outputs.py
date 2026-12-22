import json

from georest.agentkit.credentials import credential_report
from georest.agentkit.outputs import output_dir, read_output


def test_output_dir_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOREST_OUTPUT_DIR", str(tmp_path / "o"))
    assert output_dir() == tmp_path / "o"
    assert (tmp_path / "o").is_dir()


def test_read_output_table_all_rows(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("a,b\n" + "".join(f"{i},x{i}\n" for i in range(500)))
    out = read_output("t.csv", base=tmp_path)
    assert out["type"] == "table"
    assert len(out["rows"]) == 500
    assert set(out["columns"]) == {"a", "b"}


def test_read_output_rejects_traversal(tmp_path):
    (tmp_path.parent / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    out = read_output("../x.png", base=tmp_path)
    assert "error" in out


def test_read_output_image(tmp_path):
    from PIL import Image
    Image.new("RGB", (4, 4)).save(tmp_path / "i.png")
    out = read_output("i.png", base=tmp_path)
    assert out["type"] == "image" and out["mime"] == "image/png" and out["data_b64"]


def test_read_output_text_and_json(tmp_path):
    (tmp_path / "a.json").write_text('{"k": 1}')
    assert read_output("a.json", base=tmp_path) == {"type": "text", "name": "a.json", "text": '{"k": 1}'}


def test_read_output_missing_suggests(tmp_path):
    (tmp_path / "chart.png").write_bytes(b"x")
    out = read_output("chrat.png", base=tmp_path)
    assert out["did_you_mean"] == ["chart.png"]


def test_credential_report_has_no_values():
    report = credential_report({"EARTHDATA_TOKEN": "secret123", "GEMINI_API_KEY": "gk-abcdef"})
    assert "secret123" not in json.dumps(report) and "gk-abcdef" not in json.dumps(report)
    assert report["earthdata"]["configured"] and report["earthdata"]["source"] == "env"
    assert report["model"]["configured"]
    assert report["usgs"]["configured"] is False
    assert set(report) >= {"model", "google", "earth_engine", "esri", "earthdata", "usgs", "maps", "s3", "azure"}
