#!/usr/bin/env python3
"""Spatially filter composite-extracted GeoParquet files to their extract bounds.

When `osmium extract --strategy=smart` splits a composite Geofabrik PBF (e.g.
central-america, guernsey-jersey, american-oceania), archipelago or sea boundary
relations can pull neighboring islands, islets, or sub-national polygons into
adjacent country PBFs. Because those features lack ISO3166-1 tags, DuckDB stamps
them with the host extract's country_code.

This script filters any Parquet file belonging to a composite extract in
scripts/composite-extracts.json so that only rows matching the extract's
country_code and falling within its configured bbox/polygon (via
ST_PointOnSurface(geom) or ST_Point(lon, lat)) are retained.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

from extract_composites import rings_from_extract
from merge_country_parquets import sql_quote

DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "composite-extracts.json"
)
INTERNAL_KV_KEYS = {"ARROW:schema", "geo"}


def load_composite_extracts_by_cc(config_path: str) -> dict[str, dict]:
    """Return a mapping of uppercase country_code -> extract dict."""
    if not os.path.isfile(config_path):
        raise FileNotFoundError(f"Composite extracts config not found: {config_path}")
    with open(config_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    by_cc: dict[str, dict] = {}
    for src in (data.get("sources") or {}).values():
        for ext in src.get("extracts") or []:
            cc = str(ext.get("country_code", "")).strip().upper()
            if cc:
                by_cc[cc] = ext
    return by_cc


def build_extract_geojson(ext: dict) -> str:
    """Return a GeoJSON Polygon or MultiPolygon string for an extract's bbox, bboxes, or polygon."""
    rings = rings_from_extract(ext)
    if len(rings) == 1:
        return json.dumps({"type": "Polygon", "coordinates": [rings[0]]})
    return json.dumps({"type": "MultiPolygon", "coordinates": [[r] for r in rings]})


def _run_duckdb_json(query: str) -> list[dict]:
    res = subprocess.run(
        ["duckdb", "-dark-mode", "-no-init", "-json", "-c", query],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"DuckDB query failed (exit {res.returncode}): {res.stderr.strip() or res.stdout.strip()}"
        )
    stdout = res.stdout.strip()
    return json.loads(stdout) if stdout else []


def _run_duckdb_sql(sql: str) -> None:
    res = subprocess.run(
        ["duckdb", "-dark-mode", "-no-init", "-batch"],
        input=sql,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"DuckDB execution failed (exit {res.returncode}): {res.stderr.strip() or res.stdout.strip()}"
        )


def build_filter_predicate(country_code: str, columns: set[str], extract_geojson: str) -> str:
    """Build the SQL WHERE predicate for filtering a composite-extract Parquet table."""
    geo_expr = f"ST_GeomFromGeoJSON({sql_quote(extract_geojson)})"
    if "geom" in columns:
        pt_expr = "ST_PointOnSurface(geom)"
        exemptions = []
        if "admin_level" in columns:
            exemptions.append("admin_level = 2")
        if "iso3166_2" in columns:
            exemptions.append(
                f"UPPER(split_part(COALESCE(iso3166_2, ''), '-', 2)) = {sql_quote(country_code)}"
            )
        if exemptions:
            spatial_pred = f"({' OR '.join(exemptions)} OR ST_Intersects({geo_expr}, {pt_expr}))"
        else:
            spatial_pred = f"ST_Intersects({geo_expr}, {pt_expr})"
    elif "lon" in columns and "lat" in columns:
        spatial_pred = f"ST_Intersects({geo_expr}, ST_Point(lon, lat))"
    else:
        raise ValueError(f"Unsupported Parquet schema (no geom or lon/lat): {sorted(columns)}")
    return f"country_code = {sql_quote(country_code)} AND {spatial_pred}"


def filter_parquet_to_extract(
    parquet_path: str,
    country_code: str,
    ext: dict,
    row_group_size: int = 5000,
) -> tuple[int, int]:
    """Filter parquet_path in-place to rows inside ext's spatial bounds.

    Returns (kept_count, dropped_count).
    """
    quoted_in = sql_quote(parquet_path)
    desc_rows = _run_duckdb_json(f"DESCRIBE SELECT * FROM read_parquet({quoted_in});")
    columns = {row["column_name"] for row in desc_rows}

    extract_geojson = build_extract_geojson(ext)
    predicate = build_filter_predicate(country_code, columns, extract_geojson)

    count_rows = _run_duckdb_json(
        "LOAD spatial; "
        f"SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE NOT ({predicate})) AS dropped "
        f"FROM read_parquet({quoted_in});"
    )
    total = int(count_rows[0]["total"]) if count_rows else 0
    dropped = int(count_rows[0]["dropped"]) if count_rows else 0
    kept = total - dropped

    if dropped == 0:
        print(
            f"[INFO] Composite spatial filter for {country_code}: all {total} row(s) in bounds.",
            flush=True,
        )
        return kept, 0

    kv_rows = _run_duckdb_json(
        "SELECT key, value::VARCHAR AS val "
        f"FROM parquet_kv_metadata({quoted_in});"
    )
    kv_entries = []
    for row in kv_rows:
        k = row.get("key")
        if k and k not in INTERNAL_KV_KEYS:
            kv_entries.append(f"  {sql_quote(k)}: {sql_quote(row.get('val') or '')}")

    kv_clause = ""
    if kv_entries:
        kv_clause = ",\n  KV_METADATA {\n" + ",\n".join(kv_entries) + "\n  }"

    out_dir = os.path.dirname(os.path.abspath(parquet_path))
    fd, tmp_path = tempfile.mkstemp(prefix=".composite_filter_", suffix=".parquet", dir=out_dir)
    os.close(fd)
    try:
        sql = (
            "LOAD spatial;\n"
            f"COPY (\n"
            f"  SELECT * FROM read_parquet({quoted_in})\n"
            f"  WHERE {predicate}\n"
            f") TO {sql_quote(tmp_path)} (\n"
            f"  FORMAT PARQUET,\n"
            f"  COMPRESSION ZSTD,\n"
            f"  ROW_GROUP_SIZE {int(row_group_size)}{kv_clause}\n"
            f");\n"
        )
        _run_duckdb_sql(sql)
        os.replace(tmp_path, parquet_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    print(
        f"[INFO] Composite spatial filter for {country_code}: kept {kept}/{total} row(s) "
        f"(dropped {dropped} out-of-bounds/foreign row(s)).",
        flush=True,
    )
    return kept, dropped


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Spatially filter composite-extracted GeoParquet files to their extract bounds."
    )
    parser.add_argument("--country-code", required=True, help="Matrix country code (e.g. AI, GG, GU)")
    parser.add_argument("--parquet", required=True, help="Parquet file to filter in-place")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help="Path to scripts/composite-extracts.json",
    )
    parser.add_argument(
        "--row-group-size",
        type=int,
        default=5000,
        help="Parquet ROW_GROUP_SIZE when rewriting (default: 5000)",
    )
    args = parser.parse_args(argv)

    cc = args.country_code.strip().upper()
    by_cc = load_composite_extracts_by_cc(args.config)
    ext = by_cc.get(cc)
    if ext is None:
        return 0

    if not os.path.isfile(args.parquet) or os.path.getsize(args.parquet) == 0:
        return 0

    filter_parquet_to_extract(args.parquet, cc, ext, row_group_size=args.row_group_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
