"""
app.py
-------
Flask web interface for the AI-Based Product Catalogue Search System.

Routes:
    GET  /                -> main search page
    POST /api/search      -> run a search query, returns JSON SearchResult
    POST /api/drilldown    -> navigate hierarchy levels by clicking results
    GET  /api/meta        -> list of distinct OEMs (for quick-start chips)
"""

import os

from flask import Flask, jsonify, render_template, request

from search_engine import CatalogueSearchEngine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(BASE_DIR, "data", "SamplePartsData.csv")

app = Flask(__name__)
engine = CatalogueSearchEngine(CSV_PATH)


@app.route("/")
def index():
    oems = sorted(engine.df["OEM"].unique())
    return render_template("index.html", oems=oems)


@app.route("/api/search", methods=["POST"])
def api_search():
    payload = request.get_json(silent=True) or {}
    query = payload.get("query", "")
    entities = engine._detect_entities(query)
    result = engine.search(query)
    data = result.to_dict()
    # Surface detected entities to the UI so it can show "Understood: TATA > SCORPIO"
    data["detected"] = {
        "oem": entities.get("oem"),
        "vehicle": entities.get("vehicle"),
        "product": entities.get("product"),
    }
    return jsonify(data)


@app.route("/api/drilldown", methods=["POST"])
def api_drilldown():
    payload = request.get_json(silent=True) or {}
    result = engine.drill_down(
        oem=payload.get("oem"),
        vehicle=payload.get("vehicle"),
        product=payload.get("product"),
    )
    return jsonify(result.to_dict())


@app.route("/api/meta")
def api_meta():
    return jsonify({"oems": sorted(engine.df["OEM"].unique())})


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
