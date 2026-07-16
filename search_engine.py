"""
search_engine.py
-----------------
AI-Based Product Catalogue Search Engine.

Implements the scenario-based hierarchical filtering logic described in
AI_Parts_Catalogue.docx using a single flat dataset (OEM, VEHICLE, PRODUCT,
PART NO, PART DESCRIPTION).

The engine performs lightweight NLP (entity detection over a single input
string) and then routes the request through a decision engine that mirrors
the 8 scenarios in the spec:

  1. OEM only                -> list Vehicles
  2. OEM + Vehicle           -> list Products
  3. OEM + Vehicle + Product -> list Parts
  4. Vehicle only            -> resolve OEM ambiguity
  5. Product only            -> grouped OEM -> Vehicle -> Product mapping
  6. Full path + part detail keyword (e.g. FRONT/REAR) -> direct detail view
  7. Fuzzy / partial input   -> ranked suggestions (ONLY when no entity matched)
  8. Part number (full/partial) -> highest-priority direct lookup

Intent Detection:
  - Case-insensitive: "tata", "TATA", "Tata" all resolve to OEM=TATA
  - Typo-tolerant: "tataa", "mahindra", "TATAA" etc. resolved via fuzzy match
  - Scenario 7 fires ONLY when no entity can be confidently resolved
"""

import difflib
import re
from dataclasses import dataclass, field

import pandas as pd

# Extra descriptive keywords that, when combined with a full OEM+Vehicle+Product
# match, trigger the "fast track" direct detail view (Scenario 6).
DETAIL_KEYWORDS = [
    "FRONT", "REAR", "LEFT", "RIGHT", "UPPER", "LOWER",
    "HEAVY DUTY", "HD", "CERAMIC", "PERFORMANCE", "PREMIUM",
]

# Minimum fuzzy similarity ratio to confidently resolve an entity from a typo.
# 0.75 means at least 75% character sequence similarity (e.g. "TATAA" -> "TATA").
FUZZY_ENTITY_THRESHOLD = 0.75

# Minimum prefix length required for prefix-based matching.
# "sco" -> SCORPIO is allowed (3 chars); "s" -> SWIFT is not.
MIN_PREFIX_LENGTH = 3

# Brand alias map: alternate names / common spellings users type → canonical OEM
# (all keys and values must be UPPERCASE and match the CSV OEM column exactly).
OEM_ALIASES: dict[str, str] = {
    "SUZUKI":       "MARUTI",
    "MARUTI SUZUKI":"MARUTI",
    "MS":           "MARUTI",
    "MUL":          "MARUTI",
    "M&M":          "MAHINDRA",
    "M AND M":      "MAHINDRA",
    "HYUN":         "HYUNDAI",
    "HUNDAI":       "HYUNDAI",
    "HUNDEI":       "HYUNDAI",
    "HYUNDEI":      "HYUNDAI",
    "TOYATA":       "TOYOTA",
    "TOYOTTA":      "TOYOTA",
    "KIYA":         "KIA",
    "HOND":         "HONDA",
}


@dataclass
class SearchResult:
    scenario: int
    scenario_name: str
    message: str
    breadcrumb: str = ""
    mode: str = "list"          # list | grouped | detail | suggestions
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)

    def to_dict(self):
        return {
            "scenario": self.scenario,
            "scenario_name": self.scenario_name,
            "message": self.message,
            "breadcrumb": self.breadcrumb,
            "mode": self.mode,
            "columns": self.columns,
            "rows": self.rows,
        }


class CatalogueSearchEngine:
    def __init__(self, csv_path: str):
        self.df = pd.read_csv(csv_path, dtype=str).fillna("")
        self.df.columns = [c.strip().upper() for c in self.df.columns]

        # Normalised (uppercase) lookup helpers
        self.df["_OEM"] = self.df["OEM"].str.upper().str.strip()
        self.df["_VEHICLE"] = self.df["VEHICLE"].str.upper().str.strip()
        self.df["_PRODUCT"] = self.df["PRODUCT"].str.upper().str.strip()
        self.df["_PARTNO"] = self.df["PART NO"].str.upper().str.strip()
        self.df["_DESC"] = self.df["PART DESCRIPTION"].str.upper().str.strip()

        # The sample dataset contains a batch of rows where OEM == VEHICLE
        # (e.g. OEM="SCORPIO", VEHICLE="SCORPIO") which are not real
        # manufacturer entries. Genuine OEMs span several distinct vehicles,
        # so we use that to build a clean "canonical" OEM vocabulary and
        # avoid these duplicates being mistaken for OEM-level matches.
        oem_vehicle_counts = self.df.groupby("_OEM")["_VEHICLE"].nunique()
        canonical_oem_set = set(oem_vehicle_counts[oem_vehicle_counts > 1].index)

        self.oems = sorted(canonical_oem_set, key=len, reverse=True)
        self.oems_all = sorted(self.df["_OEM"].unique(), key=len, reverse=True)
        self.vehicles = sorted(self.df["_VEHICLE"].unique(), key=len, reverse=True)
        self.products = sorted(self.df["_PRODUCT"].unique(), key=len, reverse=True)
        self.partnos = sorted(self.df["_PARTNO"].unique(), key=len, reverse=True)

        self.display_cols = ["OEM", "VEHICLE", "PRODUCT", "PART NO", "PART DESCRIPTION"]

        # Pre-build prefix lookup maps for fast startswith matching.
        # Key: prefix (min MIN_PREFIX_LENGTH chars) -> set of full entity strings
        self._oem_prefix: dict[str, list[str]] = self._build_prefix_map(self.oems)
        self._vehicle_prefix: dict[str, list[str]] = self._build_prefix_map(self.vehicles)
        self._product_prefix: dict[str, list[str]] = self._build_prefix_map(self.products)

    # ------------------------------------------------------------------ #
    # Prefix map builder
    # ------------------------------------------------------------------ #
    @staticmethod
    def _build_prefix_map(vocab: list) -> dict:
        """
        Build a {prefix -> [entities]} map for all entities in vocab.
        Only prefixes >= MIN_PREFIX_LENGTH characters are stored.
        Example: "SCORPIO" -> prefixes "SCO", "SCOR", "SCORP", "SCORPI", "SCORPIO"
        """
        pm: dict[str, list] = {}
        for entity in vocab:
            if not entity:
                continue
            for length in range(MIN_PREFIX_LENGTH, len(entity) + 1):
                prefix = entity[:length]
                pm.setdefault(prefix, []).append(entity)
        return pm

    # ------------------------------------------------------------------ #
    # Fuzzy entity resolver
    # ------------------------------------------------------------------ #
    def _fuzzy_resolve(self, token: str, vocab: list, threshold: float = FUZZY_ENTITY_THRESHOLD,
                       prefix_map: dict | None = None, alias_map: dict | None = None):
        """
        Given a single token (already uppercased), resolve it to an entity
        using a 3-tier strategy:

        1. Alias map lookup — catches brand nicknames/alternate names
           ("SUZUKI" -> "MARUTI", "M&M" -> "MAHINDRA", etc.)
        2. Prefix match — token must fully equal a prefix of the entity
           ("SCORP" is a prefix of "SCORPIO"; "NEX" of "NEXON").
           Only fires when token length >= MIN_PREFIX_LENGTH.
        3. Fuzzy sequence similarity — catches typos ("TATAA" -> "TATA").

        Returns the matched entity string if confident, else None.
        """
        # --- Tier 1: alias map ---
        if alias_map and token in alias_map:
            canonical = alias_map[token]
            if canonical in [e.upper() for e in vocab]:
                return canonical

        # --- Tier 2: prefix match ---
        if prefix_map and len(token) >= MIN_PREFIX_LENGTH and token in prefix_map:
            candidates = prefix_map[token]
            if len(candidates) == 1:
                return candidates[0]
            # Multiple entities share this prefix (e.g. "SCORP" -> SCORPIO, SCORPIO N)
            # Prefer the shortest candidate (most specific at this prefix length)
            # This picks "SCORPIO" over "SCORPIO N" for "SCORP"
            return min(candidates, key=len)

        # --- Tier 3: fuzzy sequence similarity ---
        best_entity = None
        best_ratio = 0.0
        for entity in vocab:
            if not entity:
                continue
            ratio = difflib.SequenceMatcher(None, token, entity).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_entity = entity
        if best_ratio >= threshold:
            return best_entity
        return None

    # ------------------------------------------------------------------ #
    # Entity detection ("AI Interpretation Layer")
    # ------------------------------------------------------------------ #
    def _detect_entities(self, text: str):
        """
        Detect OEM / Vehicle / Product / PartNo entities from the raw query.

        Strategy:
        1. Multi-word alias substitution — replaces known brand phrases
           ("MARUTI SUZUKI" -> "MARUTI") before further processing.
        2. Exact containment matching (longest match first) — fast and precise.
        3. Token-level resolution using a 3-tier resolver:
             a. Alias map  — brand nicknames / common misspellings
             b. Prefix map — partial prefix typing ("SCORP" -> "SCORPIO")
             c. Fuzzy seq  — typo correction ("TATAA" -> "TATA")

        This ensures "maruti", "suzuki", "scorp", "nexo", "TATAA" etc.
        are all resolved correctly without falling through to Scenario 7.
        """
        q = text.upper().strip()
        q_clean = re.sub(r"[^A-Z0-9\s\-]", " ", q)
        q_clean = re.sub(r"\s+", " ", q_clean).strip()

        # --- Step 0: Multi-word alias substitution ---
        # Replace full alias phrases (longest first) so they don't get split.
        sorted_aliases = sorted(OEM_ALIASES.keys(), key=len, reverse=True)
        for alias in sorted_aliases:
            if re.search(r"(?<![A-Z])" + re.escape(alias) + r"(?![A-Z])", q_clean):
                q_clean = re.sub(
                    r"(?<![A-Z])" + re.escape(alias) + r"(?![A-Z])",
                    OEM_ALIASES[alias], q_clean, count=1
                )
                break  # apply at most one top-level substitution

        # --- Step 1: Exact / substring containment matching ---
        oem = self._find_first_containment(q_clean, self.oems)
        vehicle = self._find_first_containment(q_clean, self.vehicles)
        product = self._find_first_containment(q_clean, self.products)
        partno = self._find_partno(q_clean)

        detail_keyword = None
        for kw in DETAIL_KEYWORDS:
            if re.search(rf"\b{re.escape(kw)}\b", q_clean):
                detail_keyword = kw
                break

        # Compute leftover text after removing matched entities
        leftover = q_clean
        for matched in (oem, vehicle, product):
            if matched:
                leftover = re.sub(re.escape(matched), " ", leftover, count=1)
        if isinstance(partno, str):
            leftover = leftover.replace(partno, " ")
        leftover_clean = re.sub(r"[\d\-\s]+", " ", leftover).strip()

        # --- Step 2: Token-level resolution on leftover tokens ---
        # 3-tier: alias -> prefix -> fuzzy. Handles partial typing and typos.
        if leftover_clean and not partno:
            tokens = [t for t in leftover_clean.split() if len(t) >= MIN_PREFIX_LENGTH]
            for token in tokens:
                # Try OEM first (only if not already matched)
                if not oem:
                    matched_oem = self._fuzzy_resolve(
                        token, self.oems,
                        prefix_map=self._oem_prefix,
                        alias_map=OEM_ALIASES,
                    )
                    if matched_oem:
                        oem = matched_oem
                        leftover_clean = leftover_clean.replace(token, " ", 1).strip()
                        continue

                # Try Vehicle
                if not vehicle:
                    matched_veh = self._fuzzy_resolve(
                        token, self.vehicles,
                        prefix_map=self._vehicle_prefix,
                    )
                    if matched_veh:
                        vehicle = matched_veh
                        leftover_clean = leftover_clean.replace(token, " ", 1).strip()
                        continue

                # Try Product
                if not product:
                    matched_prod = self._fuzzy_resolve(
                        token, self.products,
                        prefix_map=self._product_prefix,
                    )
                    if matched_prod:
                        product = matched_prod
                        leftover_clean = leftover_clean.replace(token, " ", 1).strip()
                        continue

        leftover_final = re.sub(r"\s+", " ", leftover_clean).strip()

        return {
            "oem": oem,
            "vehicle": vehicle,
            "product": product,
            "partno": partno,
            "detail_keyword": detail_keyword,
            "leftover": leftover_final,
            "raw": text,
            "clean": q_clean,
        }

    @staticmethod
    def _find_first_containment(text, vocab):
        best = None  # (position, -length, entity)
        for entity in vocab:
            if not entity:
                continue
            pattern = r"(?<![A-Z0-9])" + re.escape(entity) + r"(?![A-Z0-9])"
            m = re.search(pattern, text)
            if m:
                candidate = (m.start(), -len(entity), entity)
                if best is None or candidate < best:
                    best = candidate
        return best[2] if best else None

    def _find_partno(self, text):
        # 1) Exact / contained full part number, e.g. "TP-1001"
        for pn in self.partnos:
            if pn and pn in text:
                return pn
        # 2) Partial numeric part number, e.g. "1001" — but not digits glued
        #    to letters as part of another token, e.g. the "500" in "XUV500".
        digit_groups = re.findall(r"(?<![A-Z])\d{3,}(?![A-Z])", text)
        for grp in digit_groups:
            matches = [pn for pn in self.partnos if grp in pn]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                # ambiguous partial number -> return all matches in caller
                return matches
        return None

    # ------------------------------------------------------------------ #
    # Decision engine ("Routing Logic")
    # ------------------------------------------------------------------ #
    def search(self, raw_text: str) -> SearchResult:
        if not raw_text or not raw_text.strip():
            return SearchResult(
                scenario=0, scenario_name="EMPTY_QUERY",
                message="Please enter a search term (OEM, Vehicle, Product or Part No).",
                mode="list",
            )

        ent = self._detect_entities(raw_text)
        oem, vehicle, product, partno = ent["oem"], ent["vehicle"], ent["product"], ent["partno"]

        # ---- Scenario 8: Part number — highest priority ----
        if partno:
            if isinstance(partno, list):  # ambiguous partial number match
                df = self.df[self.df["_PARTNO"].isin(partno)]
                return self._rows_result(
                    df, scenario=8, scenario_name="PART NUMBER (AMBIGUOUS)",
                    message=f"Multiple parts match partial number in '{raw_text}'. "
                            f"Showing all matches.",
                )
            df = self.df[self.df["_PARTNO"] == partno]
            return self._rows_result(
                df, scenario=8, scenario_name="DIRECT PART NUMBER SEARCH",
                message=f"Exact part match found for '{partno}'.",
                mode="detail",
            )

        # ---- Scenario 6: Full path + detail keyword -> fast track ----
        if oem and vehicle and product and ent["detail_keyword"]:
            df = self.df[
                (self.df["_OEM"] == oem)
                & (self.df["_VEHICLE"] == vehicle)
                & (self.df["_PRODUCT"] == product)
                & (self.df["_DESC"].str.contains(ent["detail_keyword"], case=False))
            ]
            if not df.empty:
                return self._rows_result(
                    df, scenario=6, scenario_name="FULLY SPECIFIC SEARCH (FAST TRACK)",
                    message="Full path detected with part detail — direct detail view.",
                    breadcrumb=f"{oem} > {vehicle} > {product} > {ent['detail_keyword']}",
                    mode="detail",
                )

        # ---- Scenario 3: OEM + Vehicle + Product ----
        if oem and vehicle and product:
            df = self.df[
                (self.df["_OEM"] == oem)
                & (self.df["_VEHICLE"] == vehicle)
                & (self.df["_PRODUCT"] == product)
            ]
            return self._rows_result(
                df, scenario=3, scenario_name="OEM + VEHICLE + PRODUCT SEARCH",
                message="Full intermediate hierarchy identified — showing Parts level.",
                breadcrumb=f"{oem} > {vehicle} > {product}",
            )

        # ---- Scenario 2: OEM + Vehicle ----
        if oem and vehicle:
            df = self.df[(self.df["_OEM"] == oem) & (self.df["_VEHICLE"] == vehicle)]
            products = sorted(df["_PRODUCT"].unique())
            return SearchResult(
                scenario=2, scenario_name="OEM + VEHICLE SEARCH",
                message="OEM and Vehicle identified — showing available Products.",
                breadcrumb=f"{oem} > {vehicle}",
                mode="list", columns=["PRODUCT"],
                rows=[{"PRODUCT": p} for p in products],
            )

        # ---- Scenario 1: OEM only ----
        if oem and not vehicle and not product:
            # Before listing vehicles for this OEM, check if the query token
            # also matches vehicles under OTHER OEMs (e.g. "scorpio" hits
            # TATA SCORPIO but Mahindra also has SCORPIO N).
            # In that case show disambiguation cards for ALL matching OEM+vehicle pairs.
            q_upper = ent["clean"]
            cross_oem_rows = []
            for tok in q_upper.split():
                if len(tok) < 3:
                    continue
                # Find all vehicles whose name starts with this token
                matched_vehs = [v for v in self.vehicles if v.startswith(tok) or tok.startswith(v[:max(3,len(tok))])]
                if matched_vehs:
                    sub = self.df[self.df["_VEHICLE"].isin(matched_vehs)]
                    oems_found = sub["_OEM"].unique()
                    if len(oems_found) > 1:
                        # Multiple OEMs for this vehicle root — show all pairs
                        for _, row in sub[["OEM","VEHICLE"]].drop_duplicates().iterrows():
                            cross_oem_rows.append({"OEM": row["OEM"], "VEHICLE": row["VEHICLE"]})
                        break
            if cross_oem_rows:
                return SearchResult(
                    scenario=4, scenario_name="VEHICLE AMBIGUOUS — MULTIPLE OEMs",
                    message="This vehicle exists under multiple brands — select your OEM.",
                    breadcrumb="? > ...",
                    mode="list", columns=["OEM", "VEHICLE"],
                    rows=cross_oem_rows,
                )
            df = self.df[self.df["_OEM"] == oem]
            vehicles = sorted(df["_VEHICLE"].unique())
            return SearchResult(
                scenario=1, scenario_name="OEM ONLY SEARCH",
                message="Only OEM identified — showing Vehicle Applications.",
                breadcrumb=f"{oem}",
                mode="list", columns=["VEHICLE"],
                rows=[{"VEHICLE": v} for v in vehicles],
            )

        # ---- Scenario 4: Vehicle only (resolve OEM ambiguity) ----
        if vehicle and not oem and not product:
            # Collect ALL vehicles whose name shares the same root as the matched vehicle
            # e.g. vehicle="SCORPIO" should also pull in "SCORPIO N" from Mahindra
            q_upper = ent["clean"]
            related_vehs = [v for v in self.vehicles
                            if v == vehicle or v.startswith(vehicle) or vehicle.startswith(v)]
            df = self.df[self.df["_VEHICLE"].isin(related_vehs)]
            oem_veh_pairs = (
                df[["OEM", "VEHICLE"]]
                .drop_duplicates()
                .sort_values(["OEM", "VEHICLE"])
                .to_dict(orient="records")
            )
            if len(set(r["OEM"] for r in oem_veh_pairs)) > 1:
                return SearchResult(
                    scenario=4, scenario_name="VEHICLE ONLY — MULTIPLE OEMs",
                    message="This vehicle exists under multiple brands — select your OEM.",
                    breadcrumb=f"? > {vehicle}",
                    mode="list", columns=["OEM", "VEHICLE"],
                    rows=oem_veh_pairs,
                )
            # Single OEM — go straight to products
            single_oem = oem_veh_pairs[0]["OEM"] if oem_veh_pairs else oem
            single_veh = oem_veh_pairs[0]["VEHICLE"] if oem_veh_pairs else vehicle
            df2 = self.df[(self.df["_OEM"] == single_oem.upper()) & (self.df["_VEHICLE"] == single_veh.upper())]
            products_list = sorted(df2["_PRODUCT"].unique())
            return SearchResult(
                scenario=2, scenario_name="VEHICLE ONLY → PRODUCTS",
                message=f"Vehicle identified under {single_oem} — showing Products.",
                breadcrumb=f"{single_oem} > {single_veh}",
                mode="list", columns=["PRODUCT"],
                rows=[{"PRODUCT": p} for p in products_list],
            )

        # ---- Scenario 5: Product only (grouped mapping) ----
        if product and not oem and not vehicle:
            df = self.df[self.df["_PRODUCT"] == product]
            grouped = (
                df[["OEM", "VEHICLE", "PRODUCT"]]
                .drop_duplicates()
                .sort_values(["OEM", "VEHICLE"])
            )
            return SearchResult(
                scenario=5, scenario_name="PRODUCT ONLY SEARCH",
                message="Product identified — showing grouped OEM/Vehicle mapping.",
                breadcrumb=f"? > ? > {product}",
                mode="grouped", columns=["OEM", "VEHICLE", "PRODUCT"],
                rows=grouped.to_dict(orient="records"),
            )

        # ---- Scenario 2b: Vehicle + Product without OEM ----
        if vehicle and product and not oem:
            df = self.df[(self.df["_VEHICLE"] == vehicle) & (self.df["_PRODUCT"] == product)]
            return self._rows_result(
                df, scenario=3, scenario_name="VEHICLE + PRODUCT SEARCH",
                message="Vehicle and Product identified — showing matching Parts.",
                breadcrumb=f"? > {vehicle} > {product}",
            )

        # ---- Scenario 2c: OEM + Product without Vehicle ----
        if oem and product and not vehicle:
            df = self.df[(self.df["_OEM"] == oem) & (self.df["_PRODUCT"] == product)]
            vehicles_list = sorted(df["_VEHICLE"].unique())
            return SearchResult(
                scenario=2, scenario_name="OEM + PRODUCT SEARCH",
                message=f"OEM and Product identified — select a Vehicle to narrow down.",
                breadcrumb=f"{oem} > ? > {product}",
                mode="list", columns=["VEHICLE"],
                rows=[{"VEHICLE": v} for v in vehicles_list],
            )

        # ---- Scenario 7: Fuzzy / partial search (LAST RESORT) ----
        # Only reaches here if NO entity was resolved — not even via fuzzy matching.
        return self._fuzzy_search(raw_text)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _rows_result(self, df, scenario, scenario_name, message, breadcrumb="", mode="list"):
        if df.empty:
            return SearchResult(
                scenario=scenario, scenario_name=scenario_name,
                message=f"No matching records found. ({message})",
                breadcrumb=breadcrumb, mode="list", columns=self.display_cols, rows=[],
            )
        rows = df[self.display_cols].drop_duplicates().to_dict(orient="records")
        return SearchResult(
            scenario=scenario, scenario_name=scenario_name, message=message,
            breadcrumb=breadcrumb, mode=mode, columns=self.display_cols, rows=rows,
        )

    def _fuzzy_search(self, raw_text: str) -> SearchResult:
        """Scenario 7 — fuzzy/partial search using difflib similarity ranking
        over a combined OEM+VEHICLE+PRODUCT+PART DESCRIPTION corpus string.
        This is the absolute last resort when no entity could be resolved."""
        q = raw_text.upper().strip()

        combined = (
            self.df["_OEM"] + " " + self.df["_VEHICLE"] + " " +
            self.df["_PRODUCT"] + " " + self.df["_DESC"]
        )
        scored = []
        for idx, corpus in combined.items():
            ratio = difflib.SequenceMatcher(a=q, b=corpus).quick_ratio()
            # Boost score if any individual query token is a substring
            token_bonus = sum(1 for tok in q.split() if tok and tok in corpus) * 0.05
            scored.append((ratio + token_bonus, idx))

        scored.sort(reverse=True)
        top = [idx for score, idx in scored[:8] if score > 0.15]

        if not top:
            return SearchResult(
                scenario=7, scenario_name="FUZZY / PARTIAL SEARCH",
                message=f"No close matches found for '{raw_text}'. "
                        f"Try an OEM, Vehicle, Product name or Part Number.",
                mode="suggestions", columns=self.display_cols, rows=[],
            )

        df = self.df.loc[top, self.display_cols].drop_duplicates()
        return SearchResult(
            scenario=7, scenario_name="FUZZY / PARTIAL SEARCH",
            message=f"Applied fuzzy matching for '{raw_text}' — ranked suggestions below.",
            mode="suggestions", columns=self.display_cols,
            rows=df.to_dict(orient="records"),
        )

    # ------------------------------------------------------------------ #
    # Convenience: drill-down support for the UI (clicking a suggestion)
    # ------------------------------------------------------------------ #
    def drill_down(self, oem=None, vehicle=None, product=None):
        df = self.df
        breadcrumb_parts = []
        if oem:
            df = df[df["_OEM"] == oem.upper()]
            breadcrumb_parts.append(oem.upper())
        if vehicle:
            df = df[df["_VEHICLE"] == vehicle.upper()]
            breadcrumb_parts.append(vehicle.upper())
        if product:
            df = df[df["_PRODUCT"] == product.upper()]
            breadcrumb_parts.append(product.upper())

        breadcrumb = " > ".join(breadcrumb_parts) if breadcrumb_parts else ""

        if oem and vehicle and product:
            return self._rows_result(
                df, scenario=3, scenario_name="DRILL-DOWN: PARTS",
                message="Showing Parts level.", breadcrumb=breadcrumb,
            )
        if oem and vehicle:
            products = sorted(df["_PRODUCT"].unique())
            return SearchResult(
                scenario=2, scenario_name="DRILL-DOWN: PRODUCTS",
                message="Showing available Products.", breadcrumb=breadcrumb,
                mode="list", columns=["PRODUCT"],
                rows=[{"PRODUCT": p} for p in products],
            )
        if oem:
            vehicles = sorted(df["_VEHICLE"].unique())
            return SearchResult(
                scenario=1, scenario_name="DRILL-DOWN: VEHICLES",
                message="Showing Vehicle Applications.", breadcrumb=breadcrumb,
                mode="list", columns=["VEHICLE"],
                rows=[{"VEHICLE": v} for v in vehicles],
            )
        oems = sorted(df["_OEM"].unique())
        return SearchResult(
            scenario=0, scenario_name="DRILL-DOWN: OEMS",
            message="Showing all OEMs.", breadcrumb="",
            mode="list", columns=["OEM"], rows=[{"OEM": o} for o in oems],
        )
