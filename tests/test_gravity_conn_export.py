"""RF-19 gravity shear-connection geometry export, calc_package['gravity_connection_geometry'] (schema
steltic.gravity_conn/1), for Steltic Nonlinear's ASCE 7-22 16.4.1.1 item 4 / 16.4.2.3 check (AISC 342-22 Table C5.7):
built from the agent's connection records and the model, verified by consistency, never dumped by the report.
RF-24 (regular packages) and RF-25 (BIM replay keeps the caller's PYTHONPATH) are tested here too.

    PYTHONPATH=$PWD:$PWD/steel_engine python -m pytest tests/test_gravity_conn_export.py -q
"""
import copy, json, os, sys
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "steel_engine")); sys.path.insert(0, ROOT)

import pytest  # noqa: E402

import consistency as C  # noqa: E402
import report as R  # noqa: E402
import gravity_connections as GC  # noqa: E402
import sections as S  # noqa: E402


def _builder(cfg, transf="Linear"):
    """Columns A1 (0,0) and A2 (1,0) with the strong axis along X, column B1 (0,1) with the strong axis along Y; at
    level 1: ele 10 W24X62 A1-A2 along X (both column flanges), ele 11 W24X62 A1-mid along Y (A1 web, girder end at the
    mid node 900), ele 14 W24X62 900-B1 (girder end, B1 flange), ele 12 W21X44 A2-901 released at I only (A2 web;
    J continuous), ele 13 W16X31 infill 900-901 (girder supports)."""
    import openseespy.opensees as ops
    import engine3d as eng
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    pts = {(0, 0): (0.0, 0.0), (1, 0): (360.0, 0.0), (0, 1): (0.0, 300.0)}
    for k, z in ((0, 0.0), (1, 156.0)):
        for (i, j), (x, y) in pts.items():
            ops.node(eng.ntag(i, j, k), x, y, z)
    for (i, j) in pts:
        ops.fix(eng.ntag(i, j, 0), 1, 1, 1, 1, 1, 1)
    ops.node(900, 0.0, 150.0, 156.0); ops.node(901, 360.0, 150.0, 156.0)
    ele = []
    for t, (i, j), d in ((1, (0, 0), "X"), (2, (1, 0), "X"), (3, (0, 1), "Y")):
        eng.add_column(t, eng.ntag(i, j, 0), eng.ntag(i, j, 1), "W14X90", d)
        ele.append((t, "col", "W14X90", eng.ntag(i, j, 0), eng.ntag(i, j, 1)))
    beams = [(10, eng.ntag(0, 0, 1), eng.ntag(1, 0, 1), "W24X62", ("both", "none")),
             (11, eng.ntag(0, 0, 1), 900, "W24X62", ("both", "none")),
             (14, 900, eng.ntag(0, 1, 1), "W24X62", ("both", "none")),
             (12, eng.ntag(1, 0, 1), 901, "W21X44", ("I", "none")),
             (13, 900, 901, "W16X31", ("both", "none"))]
    for t, n1, n2, sec, rel in beams:
        eng.add_beam(t, n1, n2, sec, releases=rel)
        ele.append((t, "beam", sec, n1, n2))
    return {"ele": ele, "z": [0.0, 156.0], "present": {0: set(pts), 1: set(pts)}, "NF": 1, "cm": {}}


def _cfg():
    return {"custom_build": _builder, "heights": [156.0], "NX": 1, "NY": 1, "SX": 360.0, "SY": 300.0}


def _geom(**kw):
    g = dict(type="single_plate", n_bolts=7, bolt_pitch_in=3.0, plate_depth_in=20.5,
             top_of_plate_below_beam_top_in=1.6, gap_in=1.0, composite_slab=True, default_used=[])
    g.update(kw)
    return g


def _pkg():
    return {"members": [], "connections": [
        {"id": "conn-floor-W24X62", "type": "single-plate shear connection", "section": "W24X62", "geometry": _geom()},
        {"id": "conn-floor-W21X44", "type": "single-plate shear connection", "section": "W21X44",
         "geometry": _geom(n_bolts=5, plate_depth_in=14.5, top_of_plate_below_beam_top_in=3.0)},
        {"id": "conn-infill-W16X31", "type": "single-plate shear connection", "section": "W16X31",
         "geometry": _geom(n_bolts=3, plate_depth_in=9.0, top_of_plate_below_beam_top_in=None, d1_in=6.0, gap_in=None,
                           default_used=["gap_in"])},
        {"id": "conn-base-gravity_col-W14X90", "type": "column base plate / anchorage", "section": "W14X90"}]}


@pytest.fixture(scope="module")
def beams():
    return GC.model_beams(_cfg())


def test_block_per_end_from_the_records_and_the_model(beams):
    blk = GC.gravity_connection_geometry(_pkg(), _cfg(), beams=beams)
    assert blk["schema"] == "steltic.gravity_conn/1" and blk["units"] == "in" and blk["source"]["engine"] == "steltic"
    el = blk["by_element"]
    assert set(el) == {"10", "11", "12", "13", "14"}
    d = S.props("W24X62")["d"]
    e = el["10"]["end_i"]
    assert e["type"] == "single_plate" and e["n_bolts"] == 7 and e["dbg_in"] == pytest.approx(18.0)
    assert e["d1_in"] == pytest.approx(1.6 + 20.5 / 2, abs=1e-3) and e["d2_in"] == pytest.approx(d - 11.85, abs=1e-3)
    assert e["gap_in"] == 1.0 and e["composite_slab"] is True and e["connection_id"] == "conn-floor-W24X62"
    assert e["geometry_source"] == {"bolts": "designed", "position": "designed", "gap": "designed"}
    assert e["default_used"] == []
    assert el["10"]["end_i"]["support"] == "column_flange" and el["10"]["end_j"]["support"] == "column_flange"
    assert el["11"]["end_i"]["support"] == "column_web" and el["11"]["end_j"]["support"] == "girder"
    assert el["14"]["end_j"]["support"] == "column_flange"          # Grid B column strong axis Y, beam along Y
    assert el["12"]["end_i"]["type"] == "single_plate" and el["12"]["end_j"]["type"] == "moment_connection"
    inf = el["13"]["end_i"]
    assert inf["d1_in"] == 6.0 and inf["gap_in"] == 0.5 and inf["default_used"] == ["gap_in"]
    assert inf["geometry_source"]["gap"] == "default" and inf["geometry_source"]["position"] == "designed"
    assert el["10"]["level"] == 1 and el["10"]["section"] == "W24X62"
    g = blk["by_group"]["W24X62"]
    assert g["n_elements"] == 3 and g["dbg_in"] == pytest.approx(18.0) and g["gap_in"] == 1.0
    assert g["dmax_in"] == pytest.approx(max(11.85, d - 11.85), abs=1e-3) and g["connection_ids"] == ["conn-floor-W24X62"]
    assert blk["unassigned_ends"] == [] and blk["conflicts"] == []


def test_no_record_geometry_means_no_block(beams):
    p = _pkg()
    for c in p["connections"]:
        c.pop("geometry", None)
    assert GC.gravity_connection_geometry(p, _cfg(), beams=beams) is None
    assert C._gravity_conn_issues(p, _cfg()) == []


def test_unassigned_and_conflicting_ends(beams):
    p = _pkg(); p["connections"] = [c for c in p["connections"] if c["id"] != "conn-infill-W16X31"]
    p["connections"].append({"id": "conn-roof-W24X62", "section": "W24X62", "geometry": _geom(levels=[1])})
    blk = GC.gravity_connection_geometry(p, _cfg(), beams=beams)
    assert any(s.startswith("13 end_i") for s in blk["unassigned_ends"]) and blk["by_element"]["13"]["end_i"] is None
    assert any("conn-floor-W24X62, conn-roof-W24X62" in s for s in blk["conflicts"])
    p["gravity_connection_geometry"] = blk
    iss = GC.issues(p, _cfg(), beams=beams)
    assert any("have no connection record with geometry" in s for s in iss)
    assert any("more than one record" in s for s in iss)
    # filters resolve the conflict: element_tags on one record, supports on the other
    p["connections"][0]["geometry"]["element_tags"] = [11, 14]
    p["connections"][-1]["geometry"].update(levels=None, supports=["column"])
    blk = GC.gravity_connection_geometry(p, _cfg(), beams=beams)
    assert blk["by_element"]["10"]["end_i"]["connection_id"] == "conn-roof-W24X62"
    assert blk["by_element"]["11"]["end_j"]["connection_id"] == "conn-floor-W24X62"
    assert any(s.startswith("11 end_i") for s in blk["conflicts"])     # column end of 11 admitted by both


def test_consistency_block_equals_helper(beams, monkeypatch):
    p = _pkg()
    p["gravity_connection_geometry"] = GC.gravity_connection_geometry(p, _cfg(), beams=beams)
    monkeypatch.setattr(GC, "model_beams", lambda cfg, info=None: beams)
    assert C._gravity_conn_issues(p, _cfg()) == []
    q = copy.deepcopy(p); q["gravity_connection_geometry"]["by_element"]["10"]["end_i"]["gap_in"] = 2.0
    iss = C._gravity_conn_issues(q, _cfg())
    assert len(iss) == 1 and "differs from the helper output" in iss[0] and "10" in iss[0]
    q = copy.deepcopy(p); q["gravity_connection_geometry"]["source"]["rev"] = "other"
    assert C._gravity_conn_issues(q, _cfg()) == []                    # source (engine rev) is not compared
    q = copy.deepcopy(p); del q["gravity_connection_geometry"]
    assert "no gravity_connection_geometry block" in C._gravity_conn_issues(q, _cfg())[0]
    q = copy.deepcopy(p); q["gravity_connection_geometry"]["schema"] = "x/1"
    assert "schema" in C._gravity_conn_issues(q, _cfg())[0]


def test_record_geometry_sanity(beams, monkeypatch):
    monkeypatch.setattr(GC, "model_beams", lambda cfg, info=None: beams)
    p = _pkg(); g = p["connections"][0]["geometry"]
    g.update(n_bolts=9, plate_depth_in=20.5, top_of_plate_below_beam_top_in=5.0, gap_in=0.0, type="welded_moment")
    p["gravity_connection_geometry"] = GC.gravity_connection_geometry(p, _cfg(), beams=beams)
    iss = " | ".join(GC.issues(p, _cfg()))
    assert "exceeds the plate depth" in iss and "extends below" in iss and "gap_in must be positive" in iss
    assert "is not one of" in iss


def test_not_seeded_and_not_dumped_by_the_report():
    assert "gravity_connection_geometry" not in C._SEEDED_KEYS
    assert "gravity_connection_geometry" in R._HARNESS_KEYS


def test_write_block_round_trip(tmp_path):
    root = tmp_path / "job"; (root / "design").mkdir(parents=True)
    src = Path(__file__).read_text(encoding="utf-8")
    start = src.index("def _builder"); end = src.index("def _geom")
    (root / "cfg.py").write_text(src[start:end] + "\ncfg = _cfg()\n", encoding="utf-8")
    (root / "design" / "calc_package.json").write_text(json.dumps(_pkg()), encoding="utf-8")
    blk = GC.write_block(str(root))
    pkg = json.loads((root / "design" / "calc_package.json").read_text(encoding="utf-8"))
    assert pkg["gravity_connection_geometry"]["by_element"] == blk["by_element"]
    assert C._gravity_conn_issues(pkg, C._load_cfg(str(root), "job")) == []


def test_rf24_regular_packages():
    for name in ("steel_engine", "contract"):
        assert (Path(ROOT) / name / "__init__.py").is_file()
    import steel_engine
    assert len(list(steel_engine.__path__)) == 1


def test_rf25_replay_keeps_the_callers_pythonpath(tmp_path, monkeypatch):
    import bim_export as B
    root = tmp_path / "job"; (root / "design").mkdir(parents=True)
    (root / "cfg.py").write_text("cfg={}", encoding="utf-8")
    pin = str(tmp_path / "pin")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([pin, str(B.ENGINE)]))
    seen = {}
    def fake(cmd, cwd, env, timeout):
        seen["pp"] = env["PYTHONPATH"]; raise RuntimeError("stop")
    monkeypatch.setattr(B, "run_worker", fake)
    with pytest.raises(RuntimeError, match="stop"):
        B.replay(root, tmp_path / "out" / "bim_package.json")
    parts = seen["pp"].split(os.pathsep)
    assert parts[:2] == [str(B.ENGINE), str(B.ENGINE.parent)] and pin in parts and parts.count(str(B.ENGINE)) == 1
