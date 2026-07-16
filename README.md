# PartLogic — AI-Based Product Catalogue Search System

A Flask web app that implements the **single-table, scenario-based hierarchical
filtering logic** described in `AI_Parts_Catalogue.docx`, using
`SamplePartsData.csv` as the dataset (OEM → Vehicle → Product → Part).

Type anything — a brand, a vehicle, a product, a part number, or a typo'd
mix of these — and the engine detects which hierarchy level(s) you've
supplied and routes you straight to the right result, skipping levels
you've already specified.

## Quick start

```bash
pip install -r requirements.txt
python app.py
```

Then open **http://localhost:5000** in your browser.

## Project structure

```
parts_search_app/
├── app.py                  # Flask routes (/, /api/search, /api/drilldown, /api/meta)
├── search_engine.py         # NLP entity detection + decision engine (the 8 scenarios)
├── requirements.txt
├── data/
│   └── SamplePartsData.csv  # OEM, VEHICLE, PRODUCT, PART NO, PART DESCRIPTION
├── templates/
│   └── index.html
└── static/
    ├── css/style.css
    └── js/script.js
```

## How the search engine works

`search_engine.py` does two things for every query:

1. **Entity detection ("AI Interpretation Layer")** — scans the input text
   for known OEM, Vehicle, Product and Part-Number values using
   word-boundary-aware containment matching (longest, left-most match wins).
   A small set of descriptive keywords (FRONT, REAR, HEAVY DUTY, CERAMIC…)
   is also detected to support the "fast track" scenario.

2. **Decision engine ("Routing Logic")** — routes the detected entities
   through the 8 scenarios from the spec:

   | # | Scenario | Trigger | Result |
   |---|----------|---------|--------|
   | 1 | OEM only | `TATA` | List of Vehicles under that OEM |
   | 2 | OEM + Vehicle | `TATA SCORPIO` | List of Products |
   | 3 | OEM + Vehicle + Product | `TATA SCORPIO BRAKE PAD` | List of Parts |
   | 4 | Vehicle only | `SCORPIO` | Resolves OEM ambiguity |
   | 5 | Product only | `BRAKE PAD` | Grouped OEM → Vehicle mapping |
   | 6 | Full path + detail keyword | `TATA SCORPIO BRAKE PAD FRONT` | Direct detail view |
   | 7 | Fuzzy / partial / typo'd | `TATA SCORP BRAK` | Ranked suggestions (difflib similarity) |
   | 8 | Part number (full or partial) | `TP-1001` or `1001` | Highest-priority direct lookup |

   Part-number detection always takes priority, exactly as the spec
   requires ("AI bypasses OEM / Vehicle / Product hierarchy detection").

3. **Drill-down** — clicking any result tile in the UI calls
   `/api/drilldown`, which re-runs the same engine logic with explicit
   OEM/Vehicle/Product parameters so users can navigate level-by-level
   (the "Progressive Drill-down Mode" from the spec) without retyping.

## A note on the sample data

Rows 81–128 of `SamplePartsData.csv` have `OEM == VEHICLE` (e.g.
`OEM="SCORPIO", VEHICLE="SCORPIO"`), which looks like a data-entry artifact
rather than real manufacturer data. The engine treats genuine OEMs as those
spanning more than one distinct vehicle, so these duplicate rows don't get
mistaken for OEM-level matches — but they're still included in results
where they're the only data available (e.g. searching `FUEL FILTER`).

## Extending it

- Swap `data/SamplePartsData.csv` for a larger catalogue — no code changes
  needed as long as the column headers match (`OEM`, `VEHICLE`, `PRODUCT`,
  `PART NO`, `PART DESCRIPTION`).
- The fuzzy matching (Scenario 7) currently uses Python's built-in
  `difflib` so the project has zero compiled dependencies. For larger
  catalogues, swapping in `rapidfuzz` (`pip install rapidfuzz`) would be a
  drop-in upgrade for speed and ranking quality.
