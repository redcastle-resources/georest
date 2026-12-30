"""fia.map_classes: an estimate table, ready to color a map by.

Offline: frames built from a recorded NJSON response and by hand.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_usfs_njson_shape import NJSON_RC  # noqa: E402

from georest.usfs import fia  # noqa: E402


def frame(rows, attribute="0002 Area of forest land, in acres", units=""):
    """``rows``: (label, estimate, se_pct, plots)."""
    out = []
    for label, est, se, n in rows:
        bad = se > 30 or n < 30
        out.append({"row": label, "column": None, "page": None, "estimate": est, "se_pct": se, "plots": n,
                    "units": units, "unreliable": bad,
                    "unreliable_reason": "SE over 30%" if bad else "", "attribute": attribute,
                    "snum": 2, "evaluation": "Colorado 082023", "forest_definition": "FIADEF"})
    return pd.DataFrame(out)


COUNTIES = frame([
    ("`08001 8001 CO Adams", 60000.0, 25.0, 40),
    ("`08003 8003 CO Alamosa", 90000.0, 20.0, 35),
    ("`08005 8005 CO Arapahoe", 5000.0, 60.0, 4),      # too uncertain
    ("`08007 8007 CO Archuleta", 520000.0, 5.0, 120),
    ("`08009 8009 CO Baca", 0.0, 0.0, 0),               # no plots: no information
    ("`08011 8011 CO Bent", 150000.0, 12.0, 60),
    ("`08013 8013 CO Boulder", 210000.0, 8.0, 80),
    ("Total", 22720000.0, 0.65, 3925),
])


def test_county_rows_get_their_census_geoid_and_name():
    m = fia.map_classes(COUNTIES)
    assert "Total" not in set(m["row"])
    assert list(m["code"]) == ["08001", "08003", "08005", "08007", "08009", "08011", "08013"]
    assert m.set_index("code").loc["08013", "name"] == "Boulder"


def test_national_forest_rows_keep_their_forest_code():
    m = fia.map_classes(frame([("`0601 Deschutes National Forest", 1.47e6, 1.2, 600),
                               ("`0602 Fremont-Winema National Forest", 2.1e6, 1.1, 700),
                               ("Total", 3.6e6, 0.8, 1300)]))
    assert list(m["code"]) == ["0601", "0602"]
    assert list(m["name"]) == ["Deschutes National Forest", "Fremont-Winema National Forest"]


def test_unreliable_rows_are_their_own_class_never_a_color_on_the_scale():
    m = fia.map_classes(COUNTIES).set_index("code")
    assert m.loc["08005", "map_class"] == fia.TOO_UNCERTAIN
    assert m.loc["08009", "map_class"] == fia.TOO_UNCERTAIN          # 0 plots is no information
    viz = fia.map_classes(COUNTIES).attrs["viz"]
    i = viz["class_values"].index(fia.TOO_UNCERTAIN)
    assert viz["class_palette"][i] not in viz["class_palette"][:i]


def test_classes_split_the_reliable_values_and_are_ordered_low_to_high():
    m = fia.map_classes(COUNTIES, n=3)
    viz = m.attrs["viz"]
    scale = [v for v in viz["class_values"] if v not in (fia.TOO_UNCERTAIN, fia.NO_ESTIMATE)]
    assert len(scale) == 3
    ok = m[~m["unreliable"]].sort_values("estimate")
    order = [scale.index(c) for c in ok["map_class"]]
    assert order == sorted(order)
    assert order[0] == 0 and order[-1] == 2
    assert "acres" in scale[0]                                       # units from the attribute


def test_every_class_on_the_map_is_in_the_legend_and_lists_line_up():
    m = fia.map_classes(COUNTIES)
    viz = m.attrs["viz"]
    assert viz["classProperty"] == "map_class"
    assert set(m["map_class"]) <= set(viz["class_values"])
    assert fia.NO_ESTIMATE in viz["class_values"]                    # areas with no row
    assert len(viz["class_values"]) == len(viz["class_palette"]) == len(viz["class_names"])
    assert all(len(c) == 6 for c in viz["class_palette"])


def test_lookup_by_code_is_plain_json_for_an_ee_dictionary():
    m = fia.map_classes(COUNTIES)
    by = m.attrs["by_code"]
    json.dumps(by)
    assert by["08013"] == {"name": "Boulder", "estimate": 210000.0, "se_pct": 8.0, "plots": 80,
                           "map_class": m.set_index("code").loc["08013", "map_class"]}


def test_a_cross_tab_maps_one_column():
    df = fia._to_frame(NJSON_RC, max_se_pct=30, min_plots=30,
                       selections=(None, "County code and name", "Forest type group"))
    total = fia.map_classes(df)
    assert list(total["code"]) == ["01001"] and total["estimate"].iloc[0] == 304659.33
    pine = fia.map_classes(df, column="`0140 Longleaf / slash pine group")
    assert pine["estimate"].iloc[0] == 12345.0
    with pytest.raises(ValueError, match="Longleaf"):
        fia.map_classes(df, column="Longleaf")


def test_fewer_distinct_values_than_classes():
    m = fia.map_classes(frame([("`08001 8001 CO Adams", 100.0, 10.0, 50),
                               ("`08003 8003 CO Alamosa", 100.0, 10.0, 50),
                               ("Total", 200.0, 7.0, 100)]), n=5)
    scale = [v for v in m.attrs["viz"]["class_values"] if v not in (fia.TOO_UNCERTAIN, fia.NO_ESTIMATE)]
    assert len(scale) == 1 and set(m["map_class"]) == {scale[0]}


def test_all_too_uncertain_still_gives_a_legend():
    m = fia.map_classes(frame([("`08001 8001 CO Adams", 100.0, 80.0, 3), ("Total", 100.0, 80.0, 3)]))
    assert list(m["map_class"]) == [fia.TOO_UNCERTAIN]
    assert m.attrs["viz"]["class_values"] == [fia.TOO_UNCERTAIN, fia.NO_ESTIMATE]


def test_a_table_with_no_codes_is_refused_with_the_fix():
    with pytest.raises(ValueError, match="County code and name"):
        fia.map_classes(frame([("`0001 Forest land", 1.0, 1.0, 100), ("Total", 1.0, 1.0, 100)])
                        .assign(row=["Forest land", "Total"]))


def test_tied_values_share_one_class_and_ranges_do_not_overlap():
    rows = [(f"`080{i:02d} 80{i:02d} CO C{i}", v, 10.0, 50) for i, v in enumerate([100, 100, 100, 100, 200, 900])]
    m = fia.map_classes(frame(rows + [("Total", 1500.0, 5.0, 300)]), n=3)
    by_value = m.groupby("estimate")["map_class"].nunique()
    assert (by_value == 1).all()
    assert m.attrs["viz"]["class_values"].count(m.loc[0, "map_class"]) == 1
    spans = [m[m["map_class"] == c]["estimate"] for c in m["map_class"].unique() if c != fia.TOO_UNCERTAIN]
    spans.sort(key=lambda s: s.min())
    assert all(a.max() < b.min() for a, b in zip(spans, spans[1:]))
