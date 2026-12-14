"""RF-31 column-base connection export, calc_package['base_connections'] (schema steltic.base_conn/1): fixity per
column axis from the model, exposed base-plate strengths (AISC 360-22 J8, F11-1, J3.7 / Table J3.2, J3.8, J2.4 /
Table J2.5), AISC 341-22 D2.6 required strengths, K_theta per AISC 342-22 commentary Eq. C-C5-1 (or a recorded
override), force-controlled classification, consistency verification, never dumped by the report.

    PYTHONPATH=$PWD:$PWD/steel_engine python -m pytest tests/test_base_conn_export.py -q
"""
import copy, json, math, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "steel_engine")); sys.path.insert(0, ROOT)

import pytest  # noqa: E402

import consistency as C  # noqa: E402
import report as R  # noqa: E402
import base_connections as BC  # noqa: E402
import gravity_connections as GC  # noqa: E402
import sections as S  # noqa: E402

SEC = "W14X90"


def _builder(cfg, transf="Linear"):
    """Four W14X90 columns, 156 in tall: A (0,0) strong X fully fixed; B (1,0) strong X, strong-axis rotation fixed only
    (DOF 5), C (0,1) pinned, D (1,1) strong Y fully fixed. One rigid beam per line at level 1."""
    import openseespy.opensees as ops
    import engine3d as eng
    ops.wipe(); ops.model("basic", "-ndm", 3, "-ndf", 6)
    pts = {(0, 0): (0.0, 0.0), (1, 0): (360.0, 0.0), (0, 1): (0.0, 300.0), (1, 1): (360.0, 300.0)}
    for k, z in ((0, 0.0), (1, 156.0)):
        for (i, j), (x, y) in pts.items():
            ops.node(eng.ntag(i, j, k), x, y, z)
    fixes = {(0, 0): (1, 1, 1, 1, 1, 1), (1, 0): (1, 1, 1, 0, 1, 1), (0, 1): (1, 1, 1, 0, 0, 0), (1, 1): (1, 1, 1, 1, 1, 1)}
    for ij, f in fixes.items():
        ops.fix(eng.ntag(*ij, 0), *f)
    ele = []
    for t, ij, d in ((1, (0, 0), "X"), (2, (1, 0), "X"), (3, (0, 1), "X"), (4, (1, 1), "Y")):
        eng.add_column(t, eng.ntag(*ij, 0), eng.ntag(*ij, 1), SEC, d)
        ele.append((t, "col", SEC, eng.ntag(*ij, 0), eng.ntag(*ij, 1)))
    for t, a, b in ((10, (0, 0), (1, 0)), (11, (0, 1), (1, 1)), (12, (0, 0), (0, 1)), (13, (1, 0), (1, 1))):
        eng.add_beam(t, eng.ntag(*a, 1), eng.ntag(*b, 1), "W24X62")
        ele.append((t, "beam", "W24X62", eng.ntag(*a, 1), eng.ntag(*b, 1)))
    return {"ele": ele, "z": [0.0, 156.0], "present": {0: set(pts), 1: set(pts)}, "NF": 1, "cm": {}}


def _cfg():
    return {"custom_build": _builder, "heights": [156.0], "NX": 1, "NY": 1, "SX": 360.0, "SY": 300.0,
            "model": {"bases": "mixed", "joints": "rigid", "gravity": "framed"}}


def _geom(**kw):
    g = {"type": "exposed_base_plate", "section": SEC,
         "column": {"Fy_ksi": 50.0, "Ry": 1.1, "R_basis": "test value"},
         "plate": {"N_in": 24.0, "B_in": 22.0, "t_in": 2.5, "grade": "A572 Gr. 50", "Fy_ksi": 50.0, "Fu_ksi": 65.0,
                   "Ry": 1.1, "Rt": 1.2, "R_basis": "test value"},
         "rods": {"n_total": 8, "dia_in": 1.25, "grade": "F1554 Gr. 55", "Fy_ksi": 55.0, "Fu_ksi": 75.0, "Ry": 1.0,
                  "Rt": 1.0, "R_basis": "test value", "threads_excluded": False,
                  "layout": {"strong": {"n_tension": 4, "f_in": 9.5}, "weak": {"n_tension": 2, "f_in": 9.0}}},
         "plate_cantilevers": {"strong": {"m_in": 5.35, "x_in": 2.86, "b_t_in": 22.0},
                               "weak": {"m_in": 5.2, "x_in": 3.2, "b_t_in": 24.0}},
         "weld": {"type": "fillet", "w_in": 0.5, "FEXX_ksi": 70.0},
         "concrete": {"fc_ksi": 4.0, "A2_over_A1": 2.0},
         "required": {"Pu_cases_kip": [300.0, -50.0], "basis": "test"},
         "default_used": []}
    for k, v in kw.items():
        if v is None:
            g.pop(k, None)
        else:
            g[k] = v
    return g


def _pkg(geom=None):
    return {"connections": [
        {"id": "conn-base-col-W14X90", "type": "column base plate / anchorage", "section": SEC,
         "design_basis": "AISC 360 J8-J9 base plate + ACI 318 Ch.17 anchorage; AISC 341-22 D2.6 (envelope)",
         "geometry": geom if geom is not None else _geom()}]}


@pytest.fixture(scope="module")
def bases():
    return BC.model_bases(_cfg())


def _node(blk, ij):
    import engine3d as eng
    return blk["by_node"][str(eng.ntag(*ij, 0))]


def test_fixity_per_column_axis_from_the_model(bases):
    blk = BC.base_connection_block(_pkg(), _cfg(), bases=bases)
    assert blk["schema"] == "steltic.base_conn/1"
    a, b, c, d = (_node(blk, ij) for ij in ((0, 0), (1, 0), (0, 1), (1, 1)))
    assert a["fixity"] == {"strong": "fixed", "weak": "fixed"} and a["dof_map"] == {"strong": 5, "weak": 4}
    assert b["fixity"] == {"strong": "fixed", "weak": "pinned"} and set(b["axes"]) == {"strong"}
    assert c["status"] == "pinned" and c["fixity"] == {"strong": "pinned", "weak": "pinned"}
    assert d["dof_map"] == {"strong": 4, "weak": 5} and d["status"] == "designed"
    assert blk["unassigned_bases"] == [] and blk["conflicts"] == []


def test_lower_bound_strength_matches_the_hand_calculation(bases):
    """P = 300 kip, strong axis, lower bound: rods 4 x 0.75 x 75 x 1.2272 = 276.1 kip (J3-1 / Table J3.2) govern;
    bearing 0.85 x 4 x sqrt(2) = 4.808 ksi (J8-2) < plate limit 2(50 x 2.5^2/4)/5.35^2 = 5.459 ksi (F11-1);
    Y = 552.2... -> M = R(N - Y)/2 + T f."""
    blk = BC.base_connection_block(_pkg(), _cfg(), bases=bases)
    s = _node(blk, (0, 0))["axes"]["strong"]
    Ab = math.pi * 1.25 ** 2 / 4
    T = 4 * 0.75 * 75 * Ab
    fp = 0.85 * 4 * math.sqrt(2.0)
    R_ = 300 + T
    Y = R_ / (fp * 22)
    M = R_ * (24 - Y) / 2 + T * 9.5
    assert s["governing_component"] == "anchor_rod_tension"
    assert s["M_lower_kipin"] == pytest.approx(M, rel=2e-3)
    assert s["P_ref_kip"] == 300.0
    # expected >= lower; upper (C5.4b.3, full expected rod tension, bearing only) >= expected
    assert s["M_expected_kipin"] >= s["M_lower_kipin"] and s["M_upper_kipin"] >= s["M_expected_kipin"]
    # M-P grid rows [P, lower, expected, upper], includes P_ref
    assert any(r[0] == 300.0 and r[1] == s["M_lower_kipin"] for r in s["M_P"])
    # stress block closed form reproduces the rod tension at M_lower
    sb = s["stress_block"]
    q = sb["q_lower_kip_per_in"]
    a = sb["N_in"] / 2 + sb["f_in"]
    Yc = a - math.sqrt(a * a - 2 * (s["M_lower_kipin"] + 300 * sb["f_in"]) / q)
    assert q * Yc - 300 == pytest.approx(T, rel=5e-3)


def test_stiffness_commentary_c_c5_1_and_override(bases):
    blk = BC.base_connection_block(_pkg(), _cfg(), bases=bases)
    s = _node(blk, (0, 0))["axes"]["strong"]
    assert s["K_basis_kind"] == "commentary_C-C5-1" and "no design authority" in s["K_source"]
    assert s["K_rot_kipin_per_rad"] == pytest.approx(s["MCE_used_kipin"] / 0.005, rel=1e-4)
    g = _geom(K_theta_kipin_per_rad={"strong": {"value": 2.5e6, "basis": "tested", "source": "test report X"}})
    blk2 = BC.base_connection_block(_pkg(g), _cfg(), bases=bases)
    s2 = _node(blk2, (0, 0))["axes"]["strong"]
    assert s2["K_rot_kipin_per_rad"] == 2500000 and s2["K_basis_kind"] == "tested"
    assert s2["K_rot_override"]["source"] == "test report X" and s2["MCE_used_kipin"] == s["MCE_used_kipin"]


def test_force_controlled_components_and_open_anchorage(bases):
    blk = BC.base_connection_block(_pkg(), _cfg(), bases=bases)
    comps = _node(blk, (0, 0))["components"]
    assert all(c["classification"] == "force" for c in comps)
    conc = [c for c in comps if c["action"] in ("anchor_concrete_tension", "anchor_concrete_shear")]
    assert conc and all(c["status"] == "not_evaluated" and c["reason"] == "ACI 318 not in corpus"
                        and c["Q_lower_bound"] is None for c in conc)
    j = [c for c in comps if c["action"] == "anchor_tension_shear"][0]
    Ab = math.pi * 1.25 ** 2 / 4
    assert "J3.8" in j["clause"] and j["phi"] == 0.75
    assert j["Fnt_kip_per_rod"]["lower_bound"] == pytest.approx(0.75 * 75 * Ab, abs=0.01)     # nominal, no phi
    assert j["Fnv_kip_per_rod"]["lower_bound"] == pytest.approx(0.450 * 75 * Ab, abs=0.01)
    names = {c["name"] for c in comps}
    assert {"concrete_bearing", "plate_flexure_compression_side", "plate_flexure_tension_side", "anchor_rod_tension",
            "weld", "anchor_rod_shear"} <= names
    assert any("ACI 318" in n for n in _node(blk, (0, 0))["not_evaluated"])
    # a source-backed anchorage value is evaluated
    g = _geom(anchorage={"tension_nominal_kip": 400.0, "tension_design_kip": 260.0, "shear_nominal_kip": 300.0,
                         "shear_design_kip": 195.0, "source": "designer calc ref"})
    blk2 = BC.base_connection_block(_pkg(g), _cfg(), bases=bases)
    c2 = [c for c in _node(blk2, (0, 0))["components"] if c["action"] == "anchor_concrete_shear"][0]
    assert c2["status"] == "evaluated" and c2["Q_lower_bound"]["value"] == 300.0


def test_d26_required_strengths_and_design_check(bases):
    blk = BC.base_connection_block(_pkg(), _cfg(), bases=bases)
    s = _node(blk, (0, 0))["axes"]["strong"]
    Zx = S.props(SEC)["Zx"]
    assert s["design_check"]["Mu_kipin"] == pytest.approx(1.1 * 1.1 * 50 * Zx, abs=0.1)
    assert "D2.6c(b)(1)" in s["design_check"]["Mu_basis"]
    assert {c["Pu_kip"] for c in s["design_check"]["cases"]} == {300.0, -50.0}
    # overstrength moment only when a ductile (plate yielding) limit state governs: rods govern here -> (b)(1)
    g = _geom(required={"Pu_cases_kip": [300.0], "Mu_omega_kipin": {"strong": 3000.0}})
    s2 = _node(BC.base_connection_block(_pkg(g), _cfg(), bases=bases), (0, 0))["axes"]["strong"]
    assert "D2.6c(b)(1)" in s2["design_check"]["Mu_basis"] and "not a ductile" in s2["design_check"]["Mu_basis"]
    sc = _node(blk, (0, 0))["shear_check"]["strong"]
    H = 156.0
    assert sc["Vu_kip"] == pytest.approx(2 * 1.1 * 50 * Zx / H, rel=1e-3)


def test_consistency_block_equals_helper_and_flags(bases, monkeypatch):
    monkeypatch.setattr(BC, "model_bases", lambda cfg, info=None: bases)
    pkg = _pkg()
    assert any("no base_connections block" in s for s in BC.issues(pkg, _cfg()))
    pkg["base_connections"] = BC.base_connection_block(pkg, _cfg(), bases=bases)
    iss = BC.issues(pkg, _cfg())
    assert not any("differs" in s for s in iss)
    assert any("D/C" in s and "> 1.0" in s for s in iss)            # this small plate does not develop 1.1RyFyZ
    bad = copy.deepcopy(pkg)
    bad["base_connections"]["by_node"][next(iter(bad["base_connections"]["by_node"]))]["fixity"]["strong"] = "x"
    assert any("differs from the helper output" in s for s in BC.issues(bad, _cfg()))
    # missing designer input (no engine default for Ry)
    g = _geom(); g["plate"].pop("Ry")
    p2 = _pkg(g); p2["base_connections"] = BC.base_connection_block(p2, _cfg(), bases=bases)
    assert any("plate.Ry" in s for s in BC.issues(p2, _cfg()))
    # consistency hook routes here, and the gravity export ignores base records
    assert C._base_conn_issues(pkg, _cfg()) == iss
    assert GC.records_with_geometry(pkg) == [] and C._gravity_conn_issues(pkg, _cfg()) == []


def test_missing_export_flagged_for_seismic_fixed_bases():
    pkg = {"connections": [{"id": "conn-base-col-W14X90", "type": "column base plate / anchorage", "section": SEC,
                            "design_basis": "AISC 360 J8-J9 base plate + ACI 318 Ch.17 anchorage; AISC 341-22 D2.6 (x)"}]}
    assert BC.missing_export_issue(pkg, {"model": {"bases": "fixed"}})
    assert not BC.missing_export_issue(pkg, {"model": {"bases": "pinned"}})
    r3 = copy.deepcopy(pkg)
    r3["connections"][0]["design_basis"] = "AISC 360-22 J8-J9 ... (R = 3: AISC 341 D2.6 does not apply)"
    assert not BC.missing_export_issue(r3, {"model": {"bases": "fixed"}})


def test_unsupported_shape_and_unassigned(bases):
    g = _geom(node_tags=[str(b["node"]) for b in bases][:1])
    blk = BC.base_connection_block(_pkg(g), _cfg(), bases=bases)
    assert len(blk["unassigned_bases"]) == 2                      # B and D are fixed and not admitted
    fake = [dict(b, section="HSS10X10X1/2") for b in bases]
    g2 = _geom(section="HSS10X10X1/2")
    blk2 = BC.base_connection_block(_pkg(g2), _cfg(), bases=fake)
    assert any(e.get("status") == "unsupported_shape" for e in blk2["by_node"].values())


def test_not_seeded_and_not_dumped_by_the_report():
    assert "base_connections" not in C._SEEDED_KEYS
    assert "base_connections" in R._HARNESS_KEYS


def test_write_block_round_trip_leaves_the_bim_package_alone(tmp_path, bases, monkeypatch):
    monkeypatch.setattr(BC, "model_bases", lambda cfg, info=None: bases)
    (tmp_path / "design").mkdir()
    (tmp_path / "cfg.py").write_text("cfg = {'heights': [156.0]}\n", encoding="utf-8")
    (tmp_path / "design" / "calc_package.json").write_text(json.dumps(_pkg()), encoding="utf-8")
    (tmp_path / "design" / "bim_package.json").write_text(json.dumps({"schema": "x"}), encoding="utf-8")
    blk = BC.write_block(str(tmp_path))
    pkg = json.loads((tmp_path / "design" / "calc_package.json").read_text(encoding="utf-8"))
    bim = json.loads((tmp_path / "design" / "bim_package.json").read_text(encoding="utf-8"))
    assert pkg["base_connections"]["by_node"] == blk["by_node"] and bim == {"schema": "x"}
    json.dumps(blk, allow_nan=False)          # finite numbers only (the BIM package rejects NaN / Infinity)
