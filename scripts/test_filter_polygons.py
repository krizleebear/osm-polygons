#!/usr/bin/env python3
import unittest
import json
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))
from filter_polygons import process_feature, filter_features, extract_relation_centres, unquote_opl

# Minimal valid polygon geometry shared by most fixtures (real osmium export always emits geometry).
POLY_GEOM = {"type": "Polygon", "coordinates": [[[11.0, 48.0], [11.1, 48.0], [11.1, 48.1], [11.0, 48.0]]]}

def feat(properties, geometry=POLY_GEOM):
    return {"type": "Feature", "geometry": geometry, "properties": properties}

class TestFilterPolygons(unittest.TestCase):

    def test_mainland_relation_enforcement_fr(self):
        # FR relation 2202162 (France Métropole)
        feature = feat({"@type": "relation", "id": 2202162, "admin_level": "3"})
        res = process_feature(feature)
        self.assertIsNotNone(res)
        self.assertEqual(res["properties"]["admin_level"], "2")
        self.assertEqual(res["properties"]["name"], "France (Métropole)")
        self.assertEqual(res["properties"]["ISO3166-1"], "FR")

        # FR relation 11980 (France)
        feature_fr = feat({"@type": "relation", "id": 11980, "admin_level": "2", "name": "France"})
        res_fr = process_feature(feature_fr)
        self.assertIsNotNone(res_fr)
        self.assertEqual(res_fr["properties"]["admin_level"], "2")
        self.assertEqual(res_fr["properties"]["ISO3166-1"], "FR")

    def test_mainland_relation_enforcement_nl(self):
        # NL relation 2323309 (European Netherlands)
        feature_nl_main = feat({"@type": "relation", "id": 2323309, "admin_level": "3", "name": "Nederland"})
        res_nl_main = process_feature(feature_nl_main)
        self.assertIsNotNone(res_nl_main)
        self.assertEqual(res_nl_main["properties"]["admin_level"], "2")
        self.assertEqual(res_nl_main["properties"]["ISO3166-1"], "NL")

        # NL relation 47796 (Kingdom of the Netherlands)
        feature_nl = feat({"@type": "relation", "id": 47796, "admin_level": "2", "name": "Koninkrijk der Nederlanden"})
        res_nl = process_feature(feature_nl)
        self.assertIsNotNone(res_nl)
        self.assertEqual(res_nl["properties"]["admin_level"], "2")
        self.assertEqual(res_nl["properties"]["ISO3166-1"], "NL")

        # PS relation 1703814 (Palestine with boundary=disputed and no admin_level in OSM)
        feature_ps = feat({"@type": "relation", "id": 1703814, "boundary": "disputed", "ISO3166-1": "PS", "name": "الأراضي الفلسطينية"})
        res_ps = process_feature(feature_ps)
        self.assertIsNotNone(res_ps)
        self.assertEqual(res_ps["properties"]["admin_level"], "2")
        self.assertEqual(res_ps["properties"]["boundary"], "administrative")
        self.assertEqual(res_ps["properties"]["ISO3166-1"], "PS")

    def test_exclude_political_census_and_historic_boundaries(self):
        # German Bundestagswahlkreis / electoral constituency with boundary=political
        bundestag = feat({"@type": "relation", "id": 3146607, "boundary": "political", "admin_level": "9", "name": "Deggendorf"})
        self.assertIsNone(process_feature(bundestag))

        # Boundary with political=election tag
        election_feat = feat({"@type": "relation", "boundary": "administrative", "political": "election", "admin_level": "9", "name": "Wahlkreis 1"})
        self.assertIsNone(process_feature(election_feat))

        # Boundary with election:parliament tag
        parliament_feat = feat({"@type": "relation", "boundary": "administrative", "election:parliament": "yes", "admin_level": "9", "name": "Constituency"})
        self.assertIsNone(process_feature(parliament_feat))

        # Census boundary
        census_feat = feat({"@type": "relation", "boundary": "census", "admin_level": "10", "name": "Census Block"})
        self.assertIsNone(process_feature(census_feat))

        # Historic boundary
        historic_feat = feat({"@type": "relation", "boundary": "historic", "admin_level": "4", "name": "Historical Duchy"})
        self.assertIsNone(process_feature(historic_feat))

        # Feature with end_date
        obsolete_feat = feat({"@type": "relation", "boundary": "administrative", "admin_level": "8", "name": "Alte Gemeinde", "end_date": "1972-01-01"})
        self.assertIsNone(process_feature(obsolete_feat))

    def test_include_traditional_statistical_and_cadastral_boundaries(self):
        # Traditional boundary (e.g. Le Marais, Belgisches Viertel)
        traditional_feat = feat({"@type": "relation", "boundary": "traditional", "name": "Glockenbachviertel"})
        res_trad = process_feature(traditional_feat)
        self.assertIsNotNone(res_trad)
        self.assertEqual(res_trad["properties"]["admin_level"], "10")
        self.assertEqual(res_trad["properties"]["area_type"], "traditional")

        # Statistical boundary (e.g. Statistischer Bezirk in German kreisfreie Städte)
        stat_feat = feat({"@type": "relation", "boundary": "statistical", "name": "Statistischer Bezirk 01"})
        res_stat = process_feature(stat_feat)
        self.assertIsNotNone(res_stat)
        self.assertEqual(res_stat["properties"]["admin_level"], "10")
        self.assertEqual(res_stat["properties"]["area_type"], "statistical")

        # Cadastral boundary (e.g. Katastralgemeinde in Austria)
        cad_feat = feat({"@type": "relation", "boundary": "cadastral", "name": "Katastralgemeinde Graz Stadt"})
        res_cad = process_feature(cad_feat)
        self.assertIsNotNone(res_cad)
        self.assertEqual(res_cad["properties"]["admin_level"], "10")
        self.assertEqual(res_cad["properties"]["area_type"], "cadastral")

        # NUTS statistical macro-regions (e.g. Highlands and Islands, NUTS-2/3) should be excluded
        nuts_feat = feat({"@type": "relation", "boundary": "statistical", "ref:nuts:2": "UKM6", "name": "Highlands and Islands"})
        self.assertIsNone(process_feature(nuts_feat))
        itl_feat = feat({"@type": "relation", "boundary": "statistical", "ref:itl:2": "TLM6", "name": "Highlands and Islands"})
        self.assertIsNone(process_feature(itl_feat))

    def test_filter_l2_border_ways(self):
        # Baarle / Vennbahn joint border way tagged admin_level=2 without ISO3166-1
        border_way = feat({
            "@type": "way",
            "id": 24718735,
            "admin_level": "2",
            "name": "Deutschland - Belgique / België / Belgien"
        })
        self.assertIsNone(process_feature(border_way))

        # Sovereign border way WITH ISO3166-1 code should be kept
        sovereign_way = feat({
            "@type": "way",
            "id": 999999,
            "admin_level": "2",
            "name": "Vatican City",
            "ISO3166-1": "VA"
        })
        res = process_feature(sovereign_way)
        self.assertIsNotNone(res)
        self.assertEqual(res["properties"]["ISO3166-1"], "VA")

        # Relations at admin_level=2 are preserved
        relation_l2 = feat({
            "@type": "relation",
            "id": 51477,
            "admin_level": "2",
            "name": "Deutschland",
            "ISO3166-1": "DE"
        })
        self.assertIsNotNone(process_feature(relation_l2))

    def test_submunicipal_boundary_admin_level_synthesis(self):
        # boundary=local_authority without admin_level -> synthesizes admin_level=10
        feature = feat({"@type": "relation", "type": "boundary", "boundary": "local_authority", "name": "District"})
        res = process_feature(feature)
        self.assertIsNotNone(res)
        self.assertEqual(res["properties"]["admin_level"], "10")

        # boundary=borough without admin_level -> synthesizes admin_level=10
        feature_b = feat({"@type": "relation", "type": "boundary", "boundary": "borough", "name": "Borough of Camden"})
        res_b = process_feature(feature_b)
        self.assertIsNotNone(res_b)
        self.assertEqual(res_b["properties"]["admin_level"], "10")

    def test_place_based_boundary_relation(self):
        cases = {"suburb": "9", "quarter": "10", "neighbourhood": "11", "borough": "9"}
        for place, expected in cases.items():
            feature = feat({"@type": "relation", "type": "boundary", "place": place, "name": "Ortsteil"})
            res = process_feature(feature)
            self.assertIsNotNone(res, place)
            self.assertEqual(res["properties"]["admin_level"], expected, place)

    def test_place_tag_on_non_boundary_relation_is_dropped(self):
        feature = feat({"@type": "relation", "type": "route", "place": "suburb", "name": "x"})
        self.assertIsNone(process_feature(feature))

    def test_nameless_level2_with_iso_kept(self):
        feature = feat({"admin_level": "2", "ISO3166-1": "AT"})
        res = process_feature(feature)
        self.assertIsNotNone(res)
        self.assertEqual(res["properties"]["name"], "AT")

    def test_nameless_level2_without_iso_dropped(self):
        feature = feat({"admin_level": "2"})
        self.assertIsNone(process_feature(feature))

    def test_non_polygonal_geometry_is_dropped(self):
        # Spec §4.2: only Polygon/MultiPolygon geometries are emitted; Point/LineString
        # leak through from osmium tags-filter referenced member nodes/ways.
        point = {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [11.71, 48.39]},
            "properties": {"admin_level": "10", "name": "Vötting", "place": "suburb"}
        }
        self.assertIsNone(process_feature(point))

        line = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[11.0, 48.0], [11.1, 48.1]]},
            "properties": {"admin_level": "8", "name": "Grenzlinie"}
        }
        self.assertIsNone(process_feature(line))

        polygon = {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[11.0, 48.0], [11.1, 48.0], [11.1, 48.1], [11.0, 48.0]]]},
            "properties": {"admin_level": "8", "name": "Stadt"}
        }
        self.assertIsNotNone(process_feature(polygon))

    def test_dynamic_synthetic_defs_loading(self):
        # Verify that dynamic synthetic defs can still be loaded via load_synthetic_defs
        import tempfile
        from filter_polygons import load_synthetic_defs, SYNTHETIC_PARENT_DEFINITIONS
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({
                "999999": {
                    "country_code": "XX",
                    "properties": {"id": 999999, "name": "Custom Parent", "admin_level": "7"},
                    "child_relation_ids": [101, 102],
                    "child_admin_level": "8"
                }
            }, f)
            temp_path = f.name
        try:
            load_synthetic_defs(temp_path)
            self.assertIn(999999, SYNTHETIC_PARENT_DEFINITIONS)
            stream = [
                feat({"id": 101, "admin_level": "8", "name": "Child 1"}),
                feat({"id": 102, "admin_level": "8", "name": "Child 2"}),
            ]
            results = list(filter_features(stream, country_code="XX"))
            self.assertEqual(len(results), 3)
            self.assertEqual(results[-1]["properties"]["name"], "Custom Parent")
        finally:
            os.remove(temp_path)
            SYNTHETIC_PARENT_DEFINITIONS.pop(999999, None)

    def test_admin_centre_enrichment(self):
        # Feature with relation @id = 62428 (Munich)
        feature = feat({"@type": "relation", "id": 62428, "admin_level": "6", "name": "München"})
        relation_centres = {
            62428: {
                "admin_centre": (11.5755, 48.1374),
                "label": (11.5754, 48.1371)
            }
        }
        res = process_feature(feature, relation_centres=relation_centres)
        self.assertIsNotNone(res)
        props = res["properties"]
        self.assertEqual(props["admin_centre:lat"], 48.1374)
        self.assertEqual(props["admin_centre:lon"], 11.5755)
        self.assertEqual(props["label:lat"], 48.1371)
        self.assertEqual(props["label:lon"], 11.5754)
        # Center coordinates should take admin_centre priority
        self.assertEqual(props["center_lat"], 48.1374)
        self.assertEqual(props["center_lon"], 11.5755)

    def test_admin_centre_metadata_enrichment(self):
        # Greater London (relation 175342) linked to London (node 107775) per Issue #9
        feature = feat({"@type": "relation", "id": 175342, "admin_level": "5", "name": "Greater London"})
        relation_centres = {
            175342: {
                "admin_centre": {
                    "osm_type": "node",
                    "osm_id": 107775,
                    "source_id": "osm:node/107775",
                    "name": "London",
                    "names_json": '{"name:en": "London", "name:fr": "Londres", "name:de": "London"}',
                    "wikidata": "Q84",
                    "lon": -0.1276,
                    "lat": 51.5074
                }
            }
        }
        res = process_feature(feature, relation_centres=relation_centres)
        self.assertIsNotNone(res)
        props = res["properties"]
        self.assertEqual(props["admin_centre:lat"], 51.5074)
        self.assertEqual(props["admin_centre:lon"], -0.1276)
        self.assertEqual(props["admin_centre:osm_type"], "node")
        self.assertEqual(props["admin_centre:osm_id"], 107775)
        self.assertEqual(props["admin_centre:source_id"], "osm:node/107775")
        self.assertEqual(props["admin_centre:name"], "London")
        self.assertEqual(props["admin_centre:names_json"], '{"name:en": "London", "name:fr": "Londres", "name:de": "London"}')
        self.assertEqual(props["admin_centre:wikidata"], "Q84")
        self.assertEqual(props["center_lat"], 51.5074)
        self.assertEqual(props["center_lon"], -0.1276)

    def test_admin_centre_missing_nullable(self):
        # Relation without admin_centre member: admin_centre properties must not be present
        feature = feat({"@type": "relation", "id": 99999, "admin_level": "8", "name": "Some Forest Boundary"})
        res = process_feature(feature, relation_centres={})
        self.assertIsNotNone(res)
        props = res["properties"]
        for key in ("admin_centre:lat", "admin_centre:lon", "admin_centre:osm_type",
                    "admin_centre:osm_id", "admin_centre:source_id", "admin_centre:name",
                    "admin_centre:names_json", "admin_centre:wikidata"):
            self.assertNotIn(key, props)

    def test_extract_relation_centres_opl_parsing(self):
        from unittest.mock import patch, MagicMock

        # Synthetic OPL lines
        # Relation with admin_centre node 107775
        opl_relations = "r175342 v1 dV c1 t1 i1 u1 Tboundary=administrative Mn107775@admin_centre\n"
        # Node with percent-encoded name and tags
        opl_nodes = "n107775 v1 dV c1 t1 i1 u1 Tname=London,name:en=London,name:fr=Londres,name:de=London,wikidata=Q84 x-0.1276 y51.5074\n"

        def mock_popen(cmd, *args, **kwargs):
            proc = MagicMock()
            if "relation" in cmd:
                proc.stdout = opl_relations.splitlines(keepends=True)
            elif "node" in cmd:
                proc.stdout = opl_nodes.splitlines(keepends=True)
            else:
                proc.stdout = []
            proc.wait.return_value = 0
            return proc

        with patch("os.path.exists", return_value=True):
            with patch("subprocess.Popen", side_effect=mock_popen):
                centres = extract_relation_centres("/fake/admin.pbf")

        self.assertIn(175342, centres)
        ac = centres[175342]["admin_centre"]
        self.assertEqual(ac["osm_type"], "node")
        self.assertEqual(ac["osm_id"], 107775)
        self.assertEqual(ac["source_id"], "osm:node/107775")
        self.assertEqual(ac["name"], "London")
        self.assertEqual(ac["wikidata"], "Q84")
        self.assertEqual(ac["lon"], -0.1276)
        self.assertEqual(ac["lat"], 51.5074)
        names = json.loads(ac["names_json"])
        self.assertEqual(names["name:en"], "London")
        self.assertEqual(names["name:fr"], "Londres")
        self.assertEqual(names["name:de"], "London")

    def test_unquote_opl_decoding(self):
        # OPL escapes the *code point* as '%' + hex + '%', not URL-encoded UTF-8 bytes.
        # Regression: urllib.parse.unquote() turned '%30ed%' into '0ed%'.
        self.assertEqual(unquote_opl("%30ed%%30f3%%30c9%%30f3%"), "ロンドン")
        self.assertEqual(unquote_opl("%4f26%%6566%;%502b%%6566%"), "伦敦;倫敦")
        self.assertEqual(unquote_opl("%0644%%0646%%062f%%0646%"), "لندن")
        self.assertEqual(unquote_opl("%1f600%"), "\U0001F600")
        self.assertEqual(unquote_opl("%a0%nbsp"), "\u00a0nbsp")
        self.assertEqual(unquote_opl("%2c%"), ",")
        self.assertEqual(unquote_opl("%3d%"), "=")
        self.assertEqual(unquote_opl("%20%"), " ")
        # '%' itself is escaped, so literal percent sequences stay untouched.
        self.assertEqual(unquote_opl("%25%"), "%")
        self.assertEqual(unquote_opl("%25%20%25%"), "%20%")
        self.assertEqual(unquote_opl("100%25%"), "100%")
        # Plain ASCII passes through unchanged (fast path, no '%').
        self.assertEqual(unquote_opl("London"), "London")
        self.assertEqual(unquote_opl(None), None)
        # Incomplete / unknown escapes are returned verbatim instead of raising.
        self.assertEqual(unquote_opl("100%"), "100%")
        self.assertEqual(unquote_opl("%zz%"), "%zz%")

    def test_extract_relation_centres_opl_escaped_names(self):
        from unittest.mock import patch, MagicMock

        # Realistic osmium OPL output for node 107775 (London): name:* values are
        # OPL-escaped as '%' + code point hex + '%'.
        opl_relations = "r175342 v1 dV c1 t1 i1 u1 Tboundary=administrative Mn107775@admin_centre\n"
        opl_nodes = (
            "n107775 v1 dV c1 t1 i1 u1 "
            "Tname=London,name:ja=%30ed%%30f3%%30c9%%30f3%,"
            "name:zh=%4f26%%6566%;%502b%%6566%,name:de=Berlin%2c%%20%Hauptstadt,"
            "wikidata=Q84 x-0.1276 y51.5074\n"
        )

        def mock_popen(cmd, *args, **kwargs):
            proc = MagicMock()
            if "relation" in cmd:
                proc.stdout = opl_relations.splitlines(keepends=True)
            elif "node" in cmd:
                proc.stdout = opl_nodes.splitlines(keepends=True)
            else:
                proc.stdout = []
            proc.wait.return_value = 0
            return proc

        with patch("os.path.exists", return_value=True):
            with patch("subprocess.Popen", side_effect=mock_popen):
                centres = extract_relation_centres("/fake/admin.pbf")

        ac = centres[175342]["admin_centre"]
        self.assertEqual(ac["name"], "London")
        names = json.loads(ac["names_json"])
        self.assertEqual(names["name:ja"], "ロンドン")
        self.assertEqual(names["name:zh"], "伦敦;倫敦")
        self.assertEqual(names["name:de"], "Berlin, Hauptstadt")

    def test_label_fallback_when_no_admin_centre(self):
        # Feature with only label coordinate
        feature = feat({"@type": "relation", "id": 12345, "admin_level": "8", "name": "Gemeinde"})
        relation_centres = {
            12345: {
                "label": (12.3456, 47.6543)
            }
        }
        res = process_feature(feature, relation_centres=relation_centres)
        self.assertIsNotNone(res)
        props = res["properties"]
        self.assertNotIn("admin_centre:lat", props)
        self.assertNotIn("admin_centre:lon", props)
        self.assertEqual(props["label:lat"], 47.6543)
        self.assertEqual(props["label:lon"], 12.3456)
        self.assertEqual(props["center_lat"], 47.6543)
        self.assertEqual(props["center_lon"], 12.3456)

    def test_filter_features_with_relation_centres(self):
        stream = [
            feat({"id": 100, "admin_level": "8", "name": "Ort A"}),
            feat({"id": 200, "admin_level": "8", "name": "Ort B"}),
        ]
        relation_centres = {
            100: {"admin_centre": (10.1, 50.1)},
            200: {"label": (10.2, 50.2)},
        }
        results = list(filter_features(stream, relation_centres=relation_centres))
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["properties"]["center_lat"], 50.1)
        self.assertEqual(results[0]["properties"]["center_lon"], 10.1)
        self.assertEqual(results[1]["properties"]["center_lat"], 50.2)
        self.assertEqual(results[1]["properties"]["center_lon"], 10.2)

    def test_area_type_derivation_precedence(self):
        # 1. Explicit place tag overrides admin_level
        f1 = feat({"admin_level": "10", "place": "quarter", "name": "Glockenbachviertel"})
        self.assertEqual(process_feature(f1)["properties"]["area_type"], "quarter")

        f2 = feat({"admin_level": "9", "place": "suburb", "name": "Schwabing"})
        self.assertEqual(process_feature(f2)["properties"]["area_type"], "suburb")

        f3 = feat({"admin_level": "10", "place": "hamlet", "name": "Weiler A"})
        self.assertEqual(process_feature(f3)["properties"]["area_type"], "hamlet")

        f3b = feat({"admin_level": "10", "place": "island", "name": "Holm Island"})
        self.assertEqual(process_feature(f3b)["properties"]["area_type"], "island")

        # Test island / islet / archipelago without explicit admin_level (synthesized level)
        f_ruegen = feat({"@type": "relation", "type": "multipolygon", "place": "island", "name": "Rügen"})
        res_ruegen = process_feature(f_ruegen)
        self.assertIsNotNone(res_ruegen)
        self.assertEqual(res_ruegen["properties"]["admin_level"], "7")
        self.assertEqual(res_ruegen["properties"]["area_type"], "island")
        self.assertEqual(res_ruegen["properties"]["name"], "Rügen")

        f_sylt = feat({"@type": "relation", "type": "multipolygon", "place": "island", "name": "Sylt"})
        res_sylt = process_feature(f_sylt)
        self.assertIsNotNone(res_sylt)
        self.assertEqual(res_sylt["properties"]["admin_level"], "7")
        self.assertEqual(res_sylt["properties"]["area_type"], "island")

        f_natural_island = feat({"@type": "relation", "type": "multipolygon", "natural": "island", "name": "Usedom"})
        res_usedom = process_feature(f_natural_island)
        self.assertIsNotNone(res_usedom)
        self.assertEqual(res_usedom["properties"]["admin_level"], "7")
        self.assertEqual(res_usedom["properties"]["area_type"], "island")

        f3c = feat({"admin_level": "10", "place": "islet", "name": "Wart Holm"})
        self.assertEqual(process_feature(f3c)["properties"]["area_type"], "islet")

        # 2. Sub-district tag
        f4 = feat({"admin_level": "10", "subdistrict": "statistischer_bezirk", "name": "Bezirk 02"})
        self.assertEqual(process_feature(f4)["properties"]["area_type"], "statistischer_bezirk")

        # 3. Boundary tag
        f5 = feat({"boundary": "traditional", "name": "Belgisches Viertel"})
        self.assertEqual(process_feature(f5)["properties"]["area_type"], "traditional")

        f6 = feat({"boundary": "cadastral", "name": "Katastralgemeinde X"})
        self.assertEqual(process_feature(f6)["properties"]["area_type"], "cadastral")

        # 4. admin_type:FR
        f7 = feat({"admin_level": "10", "admin_type:FR": "quartier", "name": "Le Marais"})
        self.assertEqual(process_feature(f7)["properties"]["area_type"], "quartier")

        # 5. Level fallbacks
        self.assertEqual(process_feature(feat({"@type": "relation", "admin_level": "2", "name": "Country"}))["properties"]["area_type"], "country")
        self.assertEqual(process_feature(feat({"admin_level": "4", "name": "State"}))["properties"]["area_type"], "state")
        self.assertEqual(process_feature(feat({"admin_level": "6", "name": "County"}))["properties"]["area_type"], "county")
        self.assertEqual(process_feature(feat({"admin_level": "8", "name": "City"}))["properties"]["area_type"], "municipality")
        self.assertEqual(process_feature(feat({"admin_level": "9", "name": "District"}))["properties"]["area_type"], "suburb")
        self.assertEqual(process_feature(feat({"admin_level": "10", "name": "Quarter"}))["properties"]["area_type"], "quarter")
        self.assertEqual(process_feature(feat({"admin_level": "11", "name": "Block"}))["properties"]["area_type"], "neighbourhood")

    def test_place_area_polygons_synthesis(self):
        # Closed way polygon with place=hamlet
        hamlet_way = feat({"@type": "way", "place": "hamlet", "name": "Weiler Kirchberg"})
        res = process_feature(hamlet_way)
        self.assertIsNotNone(res)
        self.assertEqual(res["properties"]["admin_level"], "10")
        self.assertEqual(res["properties"]["area_type"], "hamlet")

        # Multipolygon relation with place=quarter
        quarter_rel = feat({"@type": "relation", "type": "multipolygon", "place": "quarter", "name": "Kreativviertel"})
        res_q = process_feature(quarter_rel)
        self.assertIsNotNone(res_q)
        self.assertEqual(res_q["properties"]["admin_level"], "10")
        self.assertEqual(res_q["properties"]["area_type"], "quarter")

    def test_foreign_exclave_exclusion_ceuta(self):

        # Ceuta (relation 1154756, ISO3166-2=ES-CE) must be dropped when exporting MA.
        ceuta = feat({
            "@type": "relation", "id": 1154756,
            "admin_level": "4", "name": "Ceuta", "ISO3166-2": "ES-CE",
        })
        result = process_feature(ceuta, country_code="MA")
        self.assertIsNone(result, "Ceuta must be excluded from the MA export (ISO3166-2 ES-CE)")

    def test_foreign_exclave_exclusion_melilla(self):
        # Melilla (relation 5812120, ISO3166-2=ES-ML) must be dropped when exporting MA.
        melilla = feat({
            "@type": "relation", "id": 5812120,
            "admin_level": "4", "name": "Melilla", "ISO3166-2": "ES-ML",
        })
        result = process_feature(melilla, country_code="MA")
        self.assertIsNone(result, "Melilla must be excluded from the MA export (ISO3166-2 ES-ML)")

    def test_foreign_exclave_exclusion_by_relation_id(self):
        # A Ceuta-like feature without ISO3166-2 but with the known relation id is also excluded.
        ceuta_no_iso = feat({
            "@type": "relation", "id": 1154756,
            "admin_level": "4", "name": "Ceuta",
        })
        result = process_feature(ceuta_no_iso, country_code="MA")
        self.assertIsNone(result, "Ceuta must be excluded via relation id even without ISO3166-2")

    def test_foreign_exclave_normal_ma_feature_kept(self):
        # A normal Moroccan feature must not be affected by the exclusion.
        casablanca = feat({
            "@type": "relation", "id": 12345678,
            "admin_level": "6", "name": "الدار البيضاء",
        })
        result = process_feature(casablanca, country_code="MA")
        self.assertIsNotNone(result, "Regular MA feature must not be dropped")

    def test_foreign_exclave_no_exclusion_for_composite_extracts(self):
        # senegal-and-gambia (COUNTRY_CODE=SN) has no exclusion entry — Gambia features
        # must pass through unmodified.
        gambia = feat({
            "@type": "relation", "id": 192791,
            "admin_level": "2", "name": "The Gambia", "ISO3166-1": "GM",
        })
        result = process_feature(gambia, country_code="SN")
        self.assertIsNotNone(result, "Gambia features in the SN composite extract must not be dropped")

    def test_non_numeric_and_out_of_range_admin_level_dropped(self):
        # Real-world case from HN: way/224755729 with admin_level="suburb"
        hn_way = feat({
            "@type": "way",
            "@id": 224755729,
            "boundary": "administrative",
            "admin_level": "suburb",
            "name": "La San Miguel",
        })
        self.assertIsNone(process_feature(hn_way))

        for bad_lvl in ("0", "13", "-1", "abc", "4a", "²"):
            with self.subTest(admin_level=bad_lvl):
                self.assertIsNone(process_feature(feat({
                    "@type": "relation",
                    "boundary": "administrative",
                    "admin_level": bad_lvl,
                    "name": "Bad Level",
                })))

    def test_non_administrative_boundary_values_dropped(self):
        # PR protected_area with place=island/islet & CR boundary=place with place=neighbourhood
        pr_island = feat({
            "@type": "way",
            "@id": 44106736,
            "boundary": "protected_area",
            "admin_level": "7",
            "place": "island",
            "name": "Isla Caja de Muertos",
        })
        self.assertIsNone(process_feature(pr_island))

        cr_place = feat({
            "@type": "relation",
            "@id": 21261577,
            "boundary": "place",
            "admin_level": "11",
            "place": "neighbourhood",
            "name": "Finca Marañon",
        })
        self.assertIsNone(process_feature(cr_place))

        for bad_b in ("protected_area", "place", "forest", "forestry", "postal_code"):
            with self.subTest(boundary=bad_b):
                self.assertIsNone(process_feature(feat({
                    "@type": "relation",
                    "boundary": bad_b,
                    "admin_level": "8",
                    "name": "Non-Admin",
                })))

        for ok_b in ("administrative", "traditional", "statistical", "cadastral", "local_authority", "borough"):
            with self.subTest(boundary=ok_b):
                res = process_feature(feat({
                    "@type": "relation",
                    "boundary": ok_b,
                    "admin_level": "10",
                    "name": "Valid Admin",
                }))
                self.assertIsNotNone(res)

    def test_include_political_boundary_islands(self):
        # Canary Islands (e.g. Tenerife, Gran Canaria) are tagged boundary=political + place=island
        tenerife = feat({
            "@type": "relation",
            "@id": 2108882,
            "type": "multipolygon",
            "boundary": "political",
            "place": "island",
            "political_division": "insular_council",
            "ref:nuts:3": "ES709",
            "name": "Tenerife",
        })
        res_tf = process_feature(tenerife)
        self.assertIsNotNone(res_tf)
        self.assertEqual(res_tf["properties"]["boundary"], "administrative")
        self.assertEqual(res_tf["properties"]["admin_level"], "7")
        self.assertEqual(res_tf["properties"]["area_type"], "island")

        gran_canaria = feat({
            "@type": "relation",
            "@id": 2214683,
            "type": "multipolygon",
            "boundary": "political",
            "place": "island",
            "political_division": "insular_council",
            "land_area": "administrative",
            "name": "Gran Canaria",
        })
        res_gc = process_feature(gran_canaria)
        self.assertIsNotNone(res_gc)
        self.assertEqual(res_gc["properties"]["boundary"], "administrative")
        self.assertEqual(res_gc["properties"]["admin_level"], "7")
        self.assertEqual(res_gc["properties"]["area_type"], "island")

        # Non-island boundary=political (electoral constituency) must still be excluded
        constituency = feat({
            "@type": "relation",
            "@id": 3146607,
            "boundary": "political",
            "admin_level": "9",
            "name": "Deggendorf",
        })
        self.assertIsNone(process_feature(constituency))


if __name__ == "__main__":
    unittest.main()

