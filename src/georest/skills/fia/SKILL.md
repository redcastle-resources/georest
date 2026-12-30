---
name: fia
description: Forest Inventory and Analysis (FIA) estimates with their sampling errors (georest) - forest area, live tree volume, biomass, carbon or tree counts by forest type, species, owner, county, national forest or state, trends across evaluations, and how they differ from LCMS or TreeMap maps. Load for any FIA, EVALIDator, forest inventory or forest statistics question.
---
# FIA: forest inventory estimates, each with its sampling error

FIA (USDA Forest Service Forest Inventory and Analysis) is a probability sample of plots, not a census. Every
number comes from EVALIDator (FIADB-API) with a standard error and a plot count, and is reported with both. Public,
no account. Do not look these functions up: their signatures are here.

## Three choices make every estimate

- **wc**, the evaluation: a state's inventory over a span of years. `412024` is Oregon (FIPS 41) through 2024.
- **snum**, the attribute: what to estimate. 2 = forest land area (acres); 53000 = aboveground carbon in live
  trees (short tons); 10 = aboveground dry biomass of live trees; 574171 = net merchantable bole volume of live
  trees (cubic feet); 4 = number of live trees. Search for anything else.
- **rselected / cselected**, the groupings (rows, columns): exact labels, such as `"Forest type group"`,
  `"Species group"`, `"Species"`, `"Ownership group"`, `"Ownership class"`, `"County code and name"`,
  `"National Forests"`, `"Stand-size class"`, `"Reserved status class"`, `"State code"`.

As MCP tools (georest): `search_fia(query, kind="attributes"|"groupings"|"evaluations", state=...)` finds all
three, `describe_fia_grouping(label)` says what a grouping's codes mean (read it before writing a `str_filter`),
`fia_estimate(wc=[412024], snum=2, rselected=..., cselected=..., str_filter=...)` runs it, and `lcms_summary`
gives the LCMS map areas. `fia_estimate` returns every row, and a list of several states' `wc` is estimated
together. In Python:

```python
from georest.usfs import fia

OR = int(fia.find_evaluations("Oregon")["wc"].iloc[0])                    # 412024: the current one
fia.find_attributes("aboveground carbon in live trees", land_basis="Forest land", limit=5)[["snum", "description", "units", "eval_typ"]]
fia.find_groupings("owner")                                                # labels for rselected / cselected
print(fia.describe_grouping("Ownership class"))                            # codes: 11-13 National Forest, 22 BLM, ...

types = fia.estimate(OR, 2, rselected="Forest type group")                 # forest land by forest type group
types[["row", "estimate", "se_pct", "plots", "unreliable", "unreliable_reason"]]
total = types[types["row"] == "Total"].iloc[0]                             # 29.78 M acres, 0.43%, 10,592 plots
print(types["evaluation"].iloc[0], types["attribute"].iloc[0], types["forest_definition"].iloc[0], types.attrs["warnings"])
```

## Area of interest

```python
nf = fia.estimate(OR, 53000, rselected="Ownership class", str_filter="cond.owncd in (11, 12, 13)")   # national forest land
deschutes = fia.estimate(OR, 2, rselected="National Forests", str_filter="cond.adforcd = 601")       # one forest: 1.47 M acres, 1.2%
larimer = fia.estimate(82023, 574171, rselected="Species", str_filter="plot.countycd = 69")          # one county (Larimer, CO)
near = fia.estimate(82023, 2, circle=(40.59, -105.08, 50), rselected="Forest type group")            # 50 miles around a point
per_acre = fia.estimate(OR, 53000, sdenom=2, rselected="Ownership group")                            # short tons per acre
```

- `str_filter` is SQL on FIADB's stored codes, columns qualified with the full table name: `plot.countycd`,
  `plot.unitcd`, `cond.owngrpcd` (10 Forest Service, 20 other federal, 30 state and local, 40 private),
  `cond.owncd`, `cond.adforcd` (region and forest, 601 = Deschutes), `cond.fortypcd`, `tree.spcd`. The short
  aliases in `find_groupings`' `db_column` (`P.`, `C.`, `T.`) fail upstream with a bare SQL error.
- Row labels carry FIA's display order, not the stored code: `` `0001 National Forest`` is `owngrpcd = 10`,
  and `` `0601 Deschutes National Forest`` happens to match `adforcd = 601`. Take codes from `describe_grouping`.
- County: `plot.countycd` is the county FIPS without the state part; the wc already fixes the state.
- Several states as one estimate: pass every wc together, `fia.estimate([412024, 532023], 2, rselected="State code")`
  (MCP: `wc=[412024, 532023]`). Its Total row is the only correct combined error; estimates run separately
  give a right summed total but no valid error for it.

## Trends across evaluations

```python
history = fia.find_evaluations("Colorado", most_recent=False)[["wc", "years", "growth_acct"]]
for wc in (82005, 82010, 82016, 82019, 82023):
    t = fia.estimate(wc, 2).query("row == 'Total'").iloc[0]
    print(wc, round(t["estimate"]), round(t["se_pct"], 2), t["plots"])    # 82005: 22.60 M, 1.25%, 1542 ... 82023: 22.72 M, 0.65%, 3925
```

The MCP `search_fia(kind="evaluations")` lists only each state's current evaluation; earlier ones are
`statecd * 10000 + year` (82016 is Colorado through 2016), and `fia_estimate` refuses a wc that does not exist.
Consecutive annual evaluations share most of their plots (each is a rolling window of about 10 years), so they
are not independent samples: a change smaller than the two errors is not a change. Early evaluations of an annual
inventory rest on fewer plots (Colorado 2005: 1,542; 2023: 3,925). For change on the same plots, use the change,
growth, removals and mortality attributes (`eval_typ` EXPCHNG, EXPGROW, EXPREMV, EXPMORT), which need an
evaluation with growth accounting: `fia.find_evaluations(state, growth_only=True)`.

## Reporting rules

- Every value goes out with its `se_pct` and `plots`, and the evaluation (`evaluation`, e.g. "Oregon 412024")
  and attribute (`attribute`, with its snum) it came from. Tables: estimate, SE %, plots.
- `unreliable` is True when SE is over 30% or plots are under 30. Do not report that value; say it is too
  uncertain and give `unreliable_reason`. A 0-plot cell shows a 0% error: no information, not precision.
  `fia.reliable(df)` drops flagged rows; say how many were dropped.
- Totals come from the Total row (or a `str_filter` query's Total), never from adding rows: rows of one
  evaluation share strata, so a summed error is wrong. Ranking rows: leave the Total row out first.
- Cross-tabs (`cselected`) thin the plots per cell fast; expect many flagged cells.
- 95% interval: estimate x (1 +/- 1.96 x se_pct / 100), meaningful only for reliable rows.
- Carbon attributes are short tons of carbon: x 0.907185 for metric tonnes, then x 44/12 for CO2 equivalent.

## On the map

`fia.map_classes(df)` gives each row of a table grouped by area its `code` and a class (unreliable rows: grey
`fia.TOO_UNCERTAIN`, never a number on the map), plus the viz (`attrs["viz"]`) and a lookup by code
(`attrs["by_code"]`: name, estimate, se_pct, plots, map_class, shown on click). `column=` picks a cselected column.
```python
import colorsys; from georest.usfs import edw
cty = fia.map_classes(fia.estimate(82023, 2, rselected="County code and name"))      # code = county GEOID
counties = ee.FeatureCollection("TIGER/2026/Counties").filter(ee.Filter.eq("STATEFP", "08"))  # wc's state
lookup, none = ee.Dictionary(cty.attrs["by_code"]), ee.Dictionary({"map_class": fia.NO_ESTIMATE})
Map.addLayer(counties.map(lambda f: f.set(ee.Dictionary(lookup.get(f.get("GEOID"), none)))),
             cty.attrs["viz"], f"Forest land by county, FIA {cty['evaluation'].iloc[0]}")
Map.addLayer(counties, {"strokeColor": "424242", "fillColor": "00000000", "width": 1}, "County boundaries")
nf = fia.map_classes(fia.estimate(412024, 2, rselected="National Forests"))           # code = FORESTORGCODE
forests = edw.query_features("EDW_ForestSystemBoundaries_01", 1, where="region = '06'", max_allowable_offset=0.005)
for f in forests["features"]: f["properties"].update(nf.attrs["by_code"].get(f["properties"]["forestorgcode"], {"map_class": fia.NO_ESTIMATE}))
Map.addLayer(forests, nf.attrs["viz"], "Forest land by national forest, FIA Oregon 412024")
p = fia.plots("RI").fillna({"forest_type_group": "Nonforest"}).fillna("")
groups = sorted(p["forest_type_group"].unique())
pal = ["%02x%02x%02x" % tuple(int(c * 255) for c in colorsys.hsv_to_rgb(i / len(groups), .65, .8)) for i in range(len(groups))]
fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": r.pop("geometry"), "properties": r} for r in p.to_dict("records")]}
Map.addLayer(fc, {"classProperty": "forest_type_group", "class_values": groups, "class_palette": pal, "styleParams": {"pointSize": 5}},
             "FIA plots by forest type group (locations approximate)")
```

- Name layers with the attribute, "FIA" and the evaluation; plot maps show the sample, not stands. Say grey is
  too uncertain, and give key numbers with SE and plots: the map does not replace the table. 30 m maps are TreeMap.

## FIA, LCMS and TreeMap are different things

- FIA: design-based estimates from field plots, with errors; land use defines forest (a fresh clearcut is
  still forest land). LCMS (`lcms_summary`, `georest.usfs.lcms.lcms_summary(product, state=, county=,
  forest=, ...)`): 30 m classified maps of cover, use and change since 1985, by county, national forest,
  ranger district or state, with no sampling error. LCMS "Trees" is canopy cover, not forest land use.
  Report the two separately and say which is which; never present one as checking the other.
- TreeMap (Earth Engine, `projects/gtac-data-publish/assets/TreeMap/Product_Version/2023-1`, CONUS, 2016,
  2020, 2022, 2023): FIA plots imputed to every 30 m pixel. For maps and patterns; areas summed from its
  pixels are model outputs, not FIA estimates.
- Plot coordinates: public ones are perturbed (up to a mile) and some private plots swapped
  (`fia.PLOT_LOCATION_NOTE`). `fia.plots(state)` maps where the sample is, never where a tree stands.

## Pitfalls

- `find_evaluations(state)` matches a prefix: "New" lists four states. Use the full name.
- A grouping label is matched exactly ("Forest-type group" is refused with the nearest real labels); upstream
  would silently ignore it and return the ungrouped total.
- Mortality, growth or removals against an evaluation without growth accounting is refused (FIAValidationError)
  naming the fix.
- `forest_definition`: "FIADEF" (default) or "RPADEF" give different forest areas (Nevada: 10.52 M vs 7.69 M
  acres). Say which one when comparing with another source.
- A ratio of one species per acre of all forest: `sdenom=2, num_filter="tree.spcd = 746"` (Python only);
  `str_filter` would filter the denominator too.
