#!/usr/bin/env python3
"""Unit and DuckDB integration tests for scripts/filter_composite_parquet.py."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

import filter_composite_parquet

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(REPO_ROOT, "scripts", "composite-extracts.json")
HAS_DUCKDB = shutil.which("duckdb") is not None


class TestFilterCompositeParquetUnit(unittest.TestCase):
    def test_load_composite_extracts_by_cc_contains_all_25_extracts(self):
        by_cc = filter_composite_parquet.load_composite_extracts_by_cc(CONFIG_PATH)
        self.assertEqual(len(by_cc), 25)
        for cc in ("GG", "JE", "AS", "GU", "MP", "AI", "SX", "MF", "VG", "TT", "BQ", "PM"):
            self.assertIn(cc, by_cc)
        self.assertNotIn("DE", by_cc)

    def test_build_extract_geojson_for_bbox_bboxes_and_polygon(self):
        by_cc = filter_composite_parquet.load_composite_extracts_by_cc(CONFIG_PATH)
        gg_geo = json.loads(filter_composite_parquet.build_extract_geojson(by_cc["GG"]))
        self.assertEqual(gg_geo["type"], "Polygon")
        self.assertEqual(len(gg_geo["coordinates"][0]), 5)

        sx_geo = json.loads(filter_composite_parquet.build_extract_geojson(by_cc["SX"]))
        self.assertEqual(sx_geo["type"], "Polygon")
        self.assertEqual(sx_geo["coordinates"][0][0], sx_geo["coordinates"][0][-1])

        bq_geo = json.loads(filter_composite_parquet.build_extract_geojson(by_cc["BQ"]))
        self.assertEqual(bq_geo["type"], "MultiPolygon")
        self.assertEqual(len(bq_geo["coordinates"]), 2)

    def test_build_filter_predicate_variants(self):
        pred_admin = filter_composite_parquet.build_filter_predicate(
            "AI", {"country_code", "admin_level", "geom"}, '{"type":"Polygon","coordinates":[]}'
        )
        self.assertIn("admin_level = 2 OR ST_Intersects", pred_admin)
        self.assertIn("ST_PointOnSurface(geom)", pred_admin)

        pred_iso2 = filter_composite_parquet.build_filter_predicate(
            "MF",
            {"country_code", "admin_level", "iso3166_2", "geom"},
            '{"type":"Polygon","coordinates":[]}',
        )
        self.assertIn("admin_level = 2", pred_iso2)
        self.assertIn("split_part(COALESCE(iso3166_2, ''), '-', 2)", pred_iso2)
        self.assertIn("= 'MF'", pred_iso2)

        pred_fac = filter_composite_parquet.build_filter_predicate(
            "AI", {"country_code", "feature_class", "geom"}, '{"type":"Polygon","coordinates":[]}'
        )
        self.assertNotIn("admin_level = 2", pred_fac)
        self.assertIn("ST_PointOnSurface(geom)", pred_fac)

        pred_places = filter_composite_parquet.build_filter_predicate(
            "AI", {"country_code", "lon", "lat"}, '{"type":"Polygon","coordinates":[]}'
        )
        self.assertIn("ST_Point(lon, lat)", pred_places)

    def test_non_composite_country_is_noop(self):
        rc = filter_composite_parquet.main(
            [
                "--country-code",
                "DE",
                "--parquet",
                "/nonexistent/admin-polygons-DE.parquet",
                "--config",
                CONFIG_PATH,
            ]
        )
        self.assertEqual(rc, 0)


@unittest.skipUnless(HAS_DUCKDB, "duckdb CLI not available")
class TestFilterCompositeParquetDuckDB(unittest.TestCase):
    def _exec(self, sql: str) -> None:
        res = subprocess.run(
            ["duckdb", "-dark-mode", "-no-init", "-batch"],
            input=sql,
            capture_output=True,
            text=True,
            check=True,
        )
        _ = res

    def _query_json(self, sql: str) -> list[dict]:
        res = subprocess.run(
            ["duckdb", "-dark-mode", "-no-init", "-json", "-c", sql],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
        )
        out = res.stdout.strip()
        return json.loads(out) if out else []

    def test_filters_out_of_bounds_islands_and_foreign_cc_preserving_metadata(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pq_path = os.path.join(tmpdir, "AI_anguilla.admin-polygons.parquet")
            # Anguilla bbox in composite-extracts.json: [-63.48, 18.15, -62.90, 18.65]
            # Inside AI:
            #   - L2 Anguilla (country_code='AI')
            #   - L7 Scrub Island (-62.95, 18.28)
            # Outside AI (leaked from Caribbean Sea / archipelago relation):
            #   - L4 Cayo Raton / Isla Catalina in DO (-69.0, 18.35) stamped 'AI'
            #   - L10 Islet in VG (-64.5, 18.45) stamped 'AI'
            #   - L2 Dominican Republic (country_code='DO')
            self._exec(
                f"""
                LOAD spatial;
                COPY (
                    SELECT * FROM (VALUES
                        ('central-america', 'AI', 2::TINYINT, 'country', 'Anguilla',
                         ST_GeomFromText('POLYGON((-63.2 18.18, -62.95 18.18, -62.95 18.28, -63.2 18.28, -63.2 18.18))')),
                        ('central-america', 'AI', 7::TINYINT, 'island', 'Scrub Island',
                         ST_GeomFromText('POLYGON((-62.97 18.27, -62.93 18.27, -62.93 18.30, -62.97 18.30, -62.97 18.27))')),
                        ('central-america', 'AI', 4::TINYINT, 'state', 'Isla Catalina',
                         ST_GeomFromText('POLYGON((-69.05 18.34, -68.98 18.34, -68.98 18.38, -69.05 18.38, -69.05 18.34))')),
                        ('central-america', 'AI', 10::TINYINT, 'islet', 'VG Islet',
                         ST_GeomFromText('POLYGON((-64.52 18.44, -64.48 18.44, -64.48 18.46, -64.52 18.46, -64.52 18.44))')),
                        ('central-america', 'DO', 2::TINYINT, 'country', 'Dominican Republic',
                         ST_GeomFromText('POLYGON((-71.0 18.0, -68.3 18.0, -68.3 19.9, -71.0 19.9, -71.0 18.0))'))
                    ) AS t(continent, country_code, admin_level, area_type, name, geom)
                ) TO '{pq_path}' (
                    FORMAT PARQUET,
                    COMPRESSION ZSTD,
                    KV_METADATA {{
                        'source': 'OpenStreetMap',
                        'country_code': 'AI',
                        'osm_data_timestamp': '2026-11-25T01:00:00Z'
                    }}
                );
                """
            )

            rc = filter_composite_parquet.main(
                ["--country-code", "AI", "--parquet", pq_path, "--config", CONFIG_PATH]
            )
            self.assertEqual(rc, 0)

            rows = self._query_json(
                f"SELECT country_code, admin_level, name FROM read_parquet('{pq_path}') ORDER BY admin_level, name;"
            )
            self.assertEqual(
                rows,
                [
                    {"country_code": "AI", "admin_level": 2, "name": "Anguilla"},
                    {"country_code": "AI", "admin_level": 7, "name": "Scrub Island"},
                ],
            )

            kv = self._query_json(
                f"SELECT key, value::VARCHAR AS val FROM parquet_kv_metadata('{pq_path}') WHERE key IN ('source', 'country_code', 'osm_data_timestamp') ORDER BY key;"
            )
            self.assertEqual(
                {r["key"]: r["val"] for r in kv},
                {
                    "country_code": "AI",
                    "osm_data_timestamp": "2026-11-25T01:00:00Z",
                    "source": "OpenStreetMap",
                },
            )

    def test_filters_places_and_polygon_split_border(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            places_pq = os.path.join(tmpdir, "SX_sint-maarten.places.parquet")
            # SX (Sint Maarten) is south of ~18.056; MF (Saint-Martin) is north of ~18.056.
            self._exec(
                f"""
                COPY (
                    SELECT * FROM (VALUES
                        ('central-america', 'SX', 1::BIGINT, 'Philipsburg', 'town', -63.045::DOUBLE, 18.025::DOUBLE),
                        ('central-america', 'SX', 2::BIGINT, 'Marigot', 'town', -63.082::DOUBLE, 18.067::DOUBLE)
                    ) AS t(continent, country_code, osm_id, name, place_type, lon, lat)
                ) TO '{places_pq}' (FORMAT PARQUET, COMPRESSION ZSTD);
                """
            )

            rc = filter_composite_parquet.main(
                ["--country-code", "SX", "--parquet", places_pq, "--config", CONFIG_PATH]
            )
            self.assertEqual(rc, 0)

            rows = self._query_json(
                f"SELECT name FROM read_parquet('{places_pq}');"
            )
            self.assertEqual(rows, [{"name": "Philipsburg"}])

    def test_preserves_non_l2_territory_with_matching_iso3166_2_and_maritime_point_on_surface(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pq_path = os.path.join(tmpdir, "MF_saint-martin.admin-polygons.parquet")
            # MF polygon in composite-extracts.json covers roughly [-63.16, 18.053]..[-62.98, 18.14].
            # relation/1891583 (Saint-Martin, L3, iso3166_2='FR-MF') includes territorial waters,
            # placing ST_PointOnSurface(geom) in the sea west of -63.16 (e.g. -63.25, 18.04).
            self._exec(
                f"""
                LOAD spatial;
                COPY (
                    SELECT * FROM (VALUES
                        ('central-america', 'MF', 3::TINYINT, 'FR-MF', 'Saint-Martin',
                         ST_GeomFromText('POLYGON((-63.35 18.00, -63.20 18.00, -63.20 18.15, -63.35 18.15, -63.35 18.00))')),
                        ('central-america', 'MF', 7::TINYINT, NULL, 'Île Tintamarre',
                         ST_GeomFromText('POLYGON((-62.99 18.11, -62.98 18.11, -62.98 18.12, -62.99 18.12, -62.99 18.11))')),
                        ('central-america', 'MF', 6::TINYINT, NULL, 'Îles de Saint-Martin / Sint Maarten-eilanden',
                         ST_GeomFromText('POLYGON((-63.12 18.00, -63.00 18.00, -63.00 18.04, -63.12 18.04, -63.12 18.00))')),
                        ('central-america', 'SX', 3::TINYINT, 'NL-SX', 'Sint Maarten',
                         ST_GeomFromText('POLYGON((-63.20 17.90, -63.00 17.90, -63.00 17.96, -63.20 17.96, -63.20 17.90))'))
                    ) AS t(continent, country_code, admin_level, iso3166_2, name, geom)
                ) TO '{pq_path}' (FORMAT PARQUET, COMPRESSION ZSTD);
                """
            )

            rc = filter_composite_parquet.main(
                ["--country-code", "MF", "--parquet", pq_path, "--config", CONFIG_PATH]
            )
            self.assertEqual(rc, 0)

            rows = self._query_json(
                f"SELECT country_code, admin_level, name FROM read_parquet('{pq_path}') ORDER BY admin_level, name;"
            )
            self.assertEqual(
                rows,
                [
                    {"country_code": "MF", "admin_level": 3, "name": "Saint-Martin"},
                    {"country_code": "MF", "admin_level": 7, "name": "Île Tintamarre"},
                ],
            )


if __name__ == "__main__":
    unittest.main()
