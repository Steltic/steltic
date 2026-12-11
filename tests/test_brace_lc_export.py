"""Brace buckling-length export, calc_package['brace_effective_length'] (schema steltic.brace_Lc/1), for downstream
readers (Steltic Nonlinear's force-controlled brace check): the same rule as the design checks
(static_model._brace_length), pipeline-seeded text for the keyword guards, a consistency cross-check against the
member records, never dumped by the report, and carried through the BIM export.

    PYTHONPATH=$PWD:$PWD/steel_engine python -m pytest tests/test_brace_lc_export.py -q
"""
import copy, json, math, os, sys
from pathlib import Path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "steel_engine")); sys.path.insert(0, ROOT)

import pytest  # noqa: E402

import consistency as C  # noqa: E402
import report as R  # noqa: E402
import design_pipeline as DP  # noqa: E402

# X-brace pair crossing at mid-height (no node at the crossing), one single diagonal, one BRB core
COORD = {1: (0.0, 0.0, 0.0), 2: (480.0, 0.0, 180.0), 3: (0.0, 0.0, 180.0), 4: (480.0, 0.0, 0.0),
         5: (0.0, 300.0, 0.0), 6: (360.0, 300.0, 180.0), 7: (0.0, 600.0, 0.0), 8: (360.0, 600.0, 180.0)}
LWP_X = math.hypot(480.0, 180.0); LWP_S = math.hypot(360.0, 180.0)


def _model():
    return {"coord": COORD, "braces": [
        {"sec": "HSS5X5X1/2", "n1": 1, "n2": 2, "etag": 11}, {"sec": "HSS5X5X1/2", "n1": 3, "n2": 4, "etag": 12},
        {"sec": "HSS6X6X1/2", "n1": 5, "n2": 6, "etag": 13}, {"sec": "BRB4.0", "n1": 7, "n2": 8, "etag": 14}]}


MEMBER_OF = {11: "brace-HSS5X5X1/2", 12: "brace-HSS5X5X1/2", 13: "brace-HSS6X6X1/2", 14: "brace-BRB4.0"}


def test_export_follows_the_design_rule_per_element_and_group():
    blk = DP.brace_effective_length({"system": "SCBF"}, _model(), MEMBER_OF)
    assert blk["schema"] == "steltic.brace_Lc/1" and blk["units"] == "in"
    assert blk["source"]["engine"] == "steltic" and blk["source"]["rule"] == "static_model._brace_length"
    assert blk["source"]["rev"]
    el = blk["by_element"]
    assert set(el) == {"11", "12", "13"}                                        # BRB core excluded
    assert blk["excluded_member_ids"] == ["brace-BRB4.0"]
    x = el["11"]                                                                # crossing X diagonal: half length
    assert x["Lc_in"] == pytest.approx(round(LWP_X / 2, 1)) and x["L_wp_in"] == pytest.approx(round(LWP_X, 1))
    assert x["K"] == pytest.approx(0.5) and x["x_crossing"] and not x["default_used"]
    assert x["member_id"] == "brace-HSS5X5X1/2" and x["section"] == "HSS5X5X1/2"
    s = el["13"]                                                                # single diagonal: WP default
    assert s["Lc_in"] == pytest.approx(round(LWP_S, 1)) and s["K"] == 1.0 and s["default_used"]
    assert not s["x_crossing"]
    assert "conservative for the design compressive strength" in s["basis"] and "underestimated" in s["basis"]
    g = blk["by_group"]
    assert set(g) == {"HSS5X5X1/2", "HSS6X6X1/2"}
    assert g["HSS5X5X1/2"]["Lc_in"] == x["Lc_in"] and g["HSS5X5X1/2"]["n_braces"] == 2
    assert "K" not in g["HSS5X5X1/2"]                                          # K is per element only
    assert g["HSS5X5X1/2"]["member_ids"] == ["brace-HSS5X5X1/2"]
    assert g["HSS6X6X1/2"]["default_used"] and g["HSS6X6X1/2"]["governing_element"] == "13"
    # every entry agrees with the rule the design checks use
    m = _model()
    for br in m["braces"][:3]:
        Lc, _, dflt = DP.SM._brace_length({"system": "SCBF"}, m, br)
        assert el[str(br["etag"])]["Lc_in"] == pytest.approx(round(Lc, 1))
        assert el[str(br["etag"])]["default_used"] == dflt


def test_declared_lengths_win_and_are_disclosed():
    blk = DP.brace_effective_length({"system": "SCBF", "brace_length": {"HSS6X6X1/2": 300.0}}, _model(), MEMBER_OF)
    e = blk["by_element"]["13"]
    assert e["Lc_in"] == 300.0 and not e["default_used"] and "cfg['brace_length']" in e["basis"]
    assert blk["by_element"]["11"]["Lc_in"] == pytest.approx(round(LWP_X / 2, 1))   # other section: crossing rule
    blk = DP.brace_effective_length({"system": "SCBF", "brace_length_factor": 0.8}, _model(), MEMBER_OF)
    for t, L in (("11", LWP_X), ("13", LWP_S)):
        assert blk["by_element"][t]["Lc_in"] == pytest.approx(round(0.8 * L, 1))
        assert blk["by_element"][t]["K"] == pytest.approx(0.8) and "brace_length_factor" in blk["by_element"][t]["basis"]


def test_ebf_braces_exported_and_brb_only_model_writes_nothing():
    m = _model(); m["braces"] = [m["braces"][2]]
    blk = DP.brace_effective_length({"system": "EBF"}, m, MEMBER_OF)
    assert blk["by_element"]["13"]["system"] == "EBF" and blk["by_element"]["13"]["K"] == 1.0
    m = _model(); m["braces"] = [m["braces"][3]]
    assert DP.brace_effective_length({"system": "BRBF"}, m, MEMBER_OF) is None


def _pkg(lc_capacity=None, text_lc=None, extra_check=None):
    blk = DP.brace_effective_length({"system": "SCBF"}, _model(), MEMBER_OF)
    L = blk["by_group"]["HSS6X6X1/2"]["Lc_in"]
    m = {"id": "brace-HSS6X6X1/2", "inputs": {"kind": "brace", "section": "HSS6X6X1/2", "Lc_in": L},
         "capacity": {"phiPn_kip": 100.0, "Lc_in": L if lc_capacity is None else lc_capacity},
         "checks": [{"limit_state": "compression, flexural buckling E3 (Lc/r = 90) (Lc = %s in, K = 1.0)"
                                    % (round(L) if text_lc is None else text_lc), "DC": 0.5}]}
    if extra_check:
        m["checks"].append(extra_check)
    brb = {"id": "brace-BRB4.0", "inputs": {"kind": "brace", "section": "BRB4.0", "Lc_in": 400.0},
           "capacity": {"Lc_in": 123.0}}
    return {"members": [m, brb], "connections": [], "brace_effective_length": blk}


def test_consistency_passes_when_the_records_use_the_exported_length():
    assert C._brace_lc_export_issues(_pkg()) == []
    # a gusset / Whitmore row with its own Lc is not the brace length
    assert C._brace_lc_export_issues(_pkg(extra_check={"limit_state": "gusset Whitmore buckling (Lc = 9 in)",
                                                       "Lc_in": 9.0, "DC": 0.2})) == []
    assert C._brace_lc_export_issues({"members": _pkg()["members"]}) == []     # older package: no export, no rule


def test_consistency_flags_a_record_that_differs_from_the_export():
    iss = C._brace_lc_export_issues(_pkg(lc_capacity=300.0))
    assert len(iss) == 1 and "brace-HSS6X6X1/2" in iss[0] and "capacity.Lc_in" in iss[0]
    assert "brace_effective_length" in iss[0] and "cfg['brace_length']" in iss[0]
    iss = C._brace_lc_export_issues(_pkg(text_lc=150))
    assert len(iss) == 1 and "limit_state 'Lc = 150 in'" in iss[0]
    iss = C._brace_lc_export_issues(_pkg(extra_check={"limit_state": "compression E3 about y", "Lc_in": 250.0}))
    assert len(iss) == 1 and "checks[1].Lc_in" in iss[0]


def test_consistency_flags_a_hand_edited_block_and_a_brace_without_an_entry():
    p = _pkg(); p["brace_effective_length"]["by_group"]["HSS6X6X1/2"]["Lc_in"] = 100.0
    iss = C._brace_lc_export_issues(p)
    assert any("by_group HSS6X6X1/2" in i and "never edit" in i for i in iss)
    p = _pkg(); p["members"].append({"id": "brace-HSS8X8X1/2", "inputs": {"kind": "brace", "section": "HSS8X8X1/2",
                                                                          "Lc_in": 200.0}})
    iss = C._brace_lc_export_issues(p)
    assert len(iss) == 1 and "brace-HSS8X8X1/2" in iss[0] and "no brace_effective_length entry" in iss[0]


def test_export_is_pipeline_text_for_the_keyword_guards():
    assert "brace_effective_length" in C._SEEDED_KEYS
    p = _pkg(); p["brace_effective_length"]["note"] = "ZZUNIQUEWORD"
    p["brace_effective_length"]["by_element"]["13"]["basis"] = "ZZUNIQUEWORD2"
    blob = C._agent_blob(p)
    assert "zzuniqueword" not in blob and "brace_effective_length" not in blob


def test_report_never_dumps_the_export():
    p = _pkg()
    assert "brace_effective_length" in R._HARNESS_KEYS
    html = R._extra_blocks_section({"brace_effective_length": p["brace_effective_length"]})
    assert "by_element" not in html and "Brace effective length" not in html and html.strip() == ""


def test_export_survives_the_bim_export(tmp_path):
    import test_bim_export as T
    if T.MODULE != "HR":
        pytest.skip("HR package")
    from steel_engine import bim_export as B
    root = T.job(tmp_path)
    pkg = json.loads((root / "design" / T.PACKAGE).read_text(encoding="utf-8"))
    pkg["brace_effective_length"] = DP.brace_effective_length({"system": "SCBF"}, _model(), MEMBER_OF)
    B.atomic_json(root / "design" / T.PACKAGE, pkg)
    stamp = {"result": "PASS", "n_issues": 0, "issues": [], "calc_package_sha256": B.digest(root / "design" / T.PACKAGE),
             "cfg_sha256": B.digest(root / "cfg.py")}
    B.atomic_json(root / "design/consistency_result.json", stamp)
    p = B.replay(root, tmp_path / "out/bim_package.json", 20)
    assert p["readiness"]["status"] == "ready", p["readiness"]
    assert p["design_context"]["brace_effective_length"] == pkg["brace_effective_length"]


def test_design_pipeline_writes_the_export(tmp_path):
    """End to end: the demand pipeline writes the block next to members, with the group Lc_in it seeds."""
    pytest.importorskip("openseespy.opensees")
    import engine3d as E
    import test_static_demands as TS
    cfg = TS._cfg(NX=1, NY=1, heights=[156.0], custom_build=TS._chevron_build, system="SCBF")
    name = "_brace_lc_export_test"
    E.CFG[name] = cfg
    try:
        DP.design(name, outdir=str(tmp_path))
    finally:
        E.CFG.pop(name, None)
    pkg = json.load(open(tmp_path / "calc_package.json"))
    blk = pkg["brace_effective_length"]
    assert blk["schema"] == "steltic.brace_Lc/1" and len(blk["by_element"]) == 4
    br = [m for m in pkg["members"] if m["inputs"]["kind"] == "brace"]
    assert br and all(m["id"] in blk["by_group"]["HSS6X6X1/2"]["member_ids"] for m in br)
    for m in br:
        top = max(e["Lc_in"] for e in blk["by_element"].values() if e["member_id"] == m["id"])
        assert m["inputs"]["Lc_in"] == pytest.approx(top)
    assert all(e["member_id"] for e in blk["by_element"].values())
    assert C._brace_lc_export_issues(pkg) == []
