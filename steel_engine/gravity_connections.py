"""Gravity-beam shear-connection geometry export (schema steltic.gravity_conn/1, RF-19).

Downstream readers (Steltic Nonlinear: ASCE 7-22 16.4.1.1 item 4 and 16.4.2.3 with the AISC 342-22 Table C5.7
single-plate rotation limits) need the as-designed geometry of every gravity-beam shear connection: the depth of
the bolt group dbg, the distances from the bolt-group centre to the beam top and bottom (d1, d2), the gap between
the beam end and the support face and whether a composite slab restrains the connection.

Ownership (contract agreed 2026-12-12, jobs/ex8-nl-r1/admin/rf_logs/RF19_gravity_conn_contract.json):
  * the AGENT records the geometry it designed in each gravity shear-connection record,
    calc_package connections[i]['geometry'] = {type, n_bolts, bolt_pitch_in, plate_depth_in,
    top_of_plate_below_beam_top_in, gap_in, composite_slab, default_used[]} (optional d1_in to give the
    bolt-group centre directly; optional applicability filters element_tags / levels / supports);
  * gravity_connection_geometry(pkg, cfg) builds calc_package['gravity_connection_geometry'] from those records
    and the analysis model: every beam end whose major-axis moment is released in the model gets the geometry of
    the one record that applies to it (same section, filters met);
  * consistency.check verifies that the block equals the helper output and that every released gravity-beam end
    is covered. The block is NOT pipeline-seeded text (it is not in consistency._SEEDED_KEYS).

Usage after the connection records are filled:  python -m steel_engine.gravity_connections <job root>
(or write_block(root)) -- writes the block into design/calc_package.json.
"""
from __future__ import annotations

import json
import math
import os
import sys

SCHEMA = "steltic.gravity_conn/1"
RULE = ("gravity_connections.gravity_connection_geometry: every beam end whose major-axis moment is released in the "
        "analysis model takes the geometry of the one connection record with that section whose filters "
        "(element_tags / levels / supports) admit it; dbg = (n_bolts - 1) x bolt_pitch; bolt group centred on the plate: "
        "d1 = top_of_plate_below_beam_top + plate_depth / 2 (or the record's d1_in), d2 = d - d1")
TYPES_SHEAR = ("single_plate", "double_angle", "single_angle", "shear_end_plate", "tee", "seated", "other")
_DEFAULT_GAP_IN = 0.5


def _here():
    return os.path.dirname(os.path.abspath(__file__))


def _engine_rev():
    try:
        import subprocess
        r = subprocess.run(["git", "-C", _here(), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           timeout=5)
        rev = r.stdout.strip()
        return rev if r.returncode == 0 and rev else "unknown"
    except Exception:
        return "unknown"


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _engine():
    if _here() not in sys.path:
        sys.path.insert(0, _here())
    import engine3d as E
    import sections as S
    return E, S


def model_beams(cfg, info=None):
    """Beams of the built analysis model: [{tag, section, n1, n2, xyz1, xyz2, rel, level, dir, support_i, support_j}].
    `info` is an engine3d.build() result whose OpenSees domain is still current (built here when None)."""
    E, _ = _engine()
    import openseespy.opensees as ops
    if info is None:
        info = E.build(cfg, "Linear")
    rel = info.get("beam_rel") or {}
    col_dir = info.get("col_dir") or {}
    eles = info.get("ele") or []
    z = [float(v) for v in (info.get("z") or [])]
    col_at = {}
    for e in eles:
        if str(e[1]).lower() in ("col", "column"):
            for n in (e[3], e[4]):
                col_at.setdefault(n, []).append(e[0])
    out = []
    for e in eles:
        if str(e[1]).lower() != "beam":
            continue
        tag, sec, n1, n2 = e[0], e[2], e[3], e[4]
        try:
            a, b = ops.nodeCoord(n1), ops.nodeCoord(n2)
        except Exception:
            continue
        dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
        bdir = "X" if dx >= 1e-6 and dy < 1e-6 else ("Y" if dy >= 1e-6 and dx < 1e-6 else "skew")
        lev = None
        if z:
            lev = min(range(len(z)), key=lambda k: abs(z[k] - a[2]))
        def support(n):
            cols = col_at.get(n)
            if not cols:
                return "girder"
            sd = next((col_dir.get(c) for c in cols if col_dir.get(c)), None)
            if sd is None or bdir == "skew":
                return "column"
            return "column_flange" if sd == bdir else "column_web"
        out.append(dict(tag=tag, section=str(sec), n1=n1, n2=n2, rel=tuple(rel.get(tag, ("none", "none"))),
                        level=lev, dir=bdir, support_i=support(n1), support_j=support(n2)))
    return out


def _released(relz, end):
    return relz == "both" or relz == end


def _is_base_record(c):
    """Column-base records (RF-31, steltic.base_conn/1) carry their own geometry; they are not shear connections."""
    g = c.get("geometry") if isinstance(c.get("geometry"), dict) else {}
    return (str(g.get("type", "")) == "exposed_base_plate" or "column base" in str(c.get("type", "")).lower()
            or str(c.get("id", "")).startswith("conn-base"))


def records_with_geometry(pkg):
    return [c for c in (pkg.get("connections") or []) if isinstance(c, dict) and isinstance(c.get("geometry"), dict)
            and not _is_base_record(c)]


def _admits(rec, beam, end, support):
    g = rec["geometry"]
    sec = str(g.get("section") or rec.get("section") or "")
    if sec != beam["section"]:
        return False
    tags = g.get("element_tags")
    if tags is not None and str(beam["tag"]) not in {str(t) for t in tags}:
        return False
    levs = g.get("levels")
    if levs is not None and beam["level"] not in {int(v) for v in levs}:
        return False
    sups = g.get("supports")
    if sups is not None and support not in set(sups) and not (support.startswith("column") and "column" in sups):
        return False
    return True


def _end(rec, section, support, S):
    """END dict of the contract for one beam end from its connection record."""
    g = rec["geometry"]
    dflt = [str(f) for f in (g.get("default_used") or [])]
    t = str(g.get("type") or "single_plate")
    d = _num(S.props(section).get("d"))
    n, p = _num(g.get("n_bolts")), _num(g.get("bolt_pitch_in"))
    dbg = _num(g.get("dbg_in"))
    if dbg is None and n is not None and p is not None:
        dbg = (n - 1.0) * p
    pos = "designed"
    d1 = _num(g.get("d1_in"))
    tp, hp = _num(g.get("top_of_plate_below_beam_top_in")), _num(g.get("plate_depth_in"))
    if d1 is None and tp is not None and hp is not None:
        d1 = tp + hp / 2.0
    if d1 is None and d is not None:
        d1 = d / 2.0; pos = "default"
        dflt.append("d1_in")
    gap = _num(g.get("gap_in"))
    gsrc = "designed"
    if gap is None:
        gap = _DEFAULT_GAP_IN; gsrc = "default"; dflt.append("gap_in")
    comp = g.get("composite_slab")
    if comp is None:
        comp = True; dflt.append("composite_slab")
    bolts = "default" if ({"n_bolts", "bolt_pitch_in", "dbg_in"} & set(dflt) or dbg is None) else "designed"
    if {"d1_in", "top_of_plate_below_beam_top_in", "plate_depth_in"} & set(dflt):
        pos = "default"
    if "gap_in" in dflt:
        gsrc = "default"
    src = dict(bolts=bolts, position=pos, gap=gsrc)
    if isinstance(g.get("geometry_source"), dict):            # an explicit declaration can only downgrade
        for k, v in g["geometry_source"].items():
            if k in src and v == "default":
                src[k] = "default"
    d2 = (d - d1) if (d is not None and d1 is not None) else None
    e = {"type": t, "composite_slab": bool(comp),
         "n_bolts": int(n) if n is not None else None, "bolt_pitch_in": p,
         "dbg_in": round(dbg, 3) if dbg is not None else None,
         "d1_in": round(d1, 3) if d1 is not None else None, "d2_in": round(d2, 3) if d2 is not None else None,
         "gap_in": round(gap, 3), "support": support, "geometry_source": src,
         "default_used": sorted(set(dflt)), "connection_id": rec.get("id"),
         "basis": "connection record %s: %s%s, plate %s in deep with its top %s in below the beam top, gap %s in, %s slab"
                  % (rec.get("id", "?"),
                     ("%d bolts at %g in" % (int(n), p)) if (n is not None and p is not None) else "dbg %s in" % dbg,
                     "" if dbg is None else " (dbg %.2f in)" % dbg, g.get("plate_depth_in", "n/a"),
                     g.get("top_of_plate_below_beam_top_in", "n/a"), round(gap, 3),
                     "with composite" if comp else "without")}
    return e


def gravity_connection_geometry(pkg, cfg, info=None, beams=None):
    """The calc_package['gravity_connection_geometry'] block (schema steltic.gravity_conn/1), or None when no
    connection record carries 'geometry'. `beams` (model_beams output) avoids a rebuild."""
    recs = records_with_geometry(pkg)
    if not recs:
        return None
    _, S = _engine()
    beams = model_beams(cfg, info) if beams is None else beams
    by_el, unassigned, conflicts = {}, [], []
    for b in beams:
        relz = b["rel"][0]
        if relz not in ("I", "J", "both"):
            continue                                            # moment-connected both ends: not a gravity shear end
        ent = {"section": b["section"], "level": b["level"]}
        for end, key, sup in (("I", "end_i", b["support_i"]), ("J", "end_j", b["support_j"])):
            if not _released(relz, end):
                ent[key] = {"type": "moment_connection", "support": sup,
                            "basis": "major-axis moment not released at this end in the analysis model"}
                continue
            m = [r for r in recs if _admits(r, b, end, sup)]
            if len(m) > 1:
                conflicts.append("%s %s (%s): %s" % (b["tag"], key, b["section"], ", ".join(str(r.get("id")) for r in m)))
            if not m:
                unassigned.append("%s %s (%s, level %s, %s)" % (b["tag"], key, b["section"], b["level"], sup))
                ent[key] = None
                continue
            ent[key] = _end(m[0], b["section"], sup, S)
        by_el[str(b["tag"])] = ent
    by_grp = {}
    for t, ent in by_el.items():
        for key in ("end_i", "end_j"):
            e = ent.get(key)
            if not isinstance(e, dict) or e.get("type") == "moment_connection":
                continue
            g = by_grp.setdefault(ent["section"], {"type": e["type"], "n_elements": 0, "connection_ids": [],
                                                   "dbg_in": None, "dmax_in": None, "gap_in": None,
                                                   "composite_slab": False, "default_used": []})
            if g["type"] != e["type"]:
                g["type"] = "mixed"
            dmax = max(v for v in (e.get("d1_in"), e.get("d2_in")) if v is not None) if (
                e.get("d1_in") is not None or e.get("d2_in") is not None) else None
            if e.get("dbg_in") is not None:
                g["dbg_in"] = e["dbg_in"] if g["dbg_in"] is None else max(g["dbg_in"], e["dbg_in"])
            if dmax is not None:
                g["dmax_in"] = dmax if g["dmax_in"] is None else max(g["dmax_in"], dmax)
            g["gap_in"] = e["gap_in"] if g["gap_in"] is None else min(g["gap_in"], e["gap_in"])
            g["composite_slab"] = bool(g["composite_slab"] or e["composite_slab"])
            g["default_used"] = sorted(set(g["default_used"]) | set(e.get("default_used") or []))
            if e.get("connection_id") and e["connection_id"] not in g["connection_ids"]:
                g["connection_ids"].append(e["connection_id"])
    cnt = {}
    for ent in by_el.values():
        cnt[ent["section"]] = cnt.get(ent["section"], 0) + 1
    for sec, g in by_grp.items():
        g["n_elements"] = cnt.get(sec, 0)
        g["connection_ids"] = sorted(g["connection_ids"])
    return {"schema": SCHEMA, "units": "in",
            "source": {"engine": "steltic", "rev": _engine_rev(), "rule": RULE},
            "note": "Built by gravity_connections.gravity_connection_geometry(pkg, cfg) from the agent's connection "
                    "records (connections[i].geometry) and the analysis model; edit the records, never this block.",
            "by_element": by_el, "by_group": by_grp,
            "unassigned_ends": unassigned, "conflicts": conflicts}


def _strip_source(blk):
    return {k: v for k, v in (blk or {}).items() if k != "source"}


def issues(pkg, cfg, beams=None):
    """Consistency findings for the export (list of strings)."""
    if not isinstance(pkg, dict):
        return []
    blk = pkg.get("gravity_connection_geometry")
    recs = records_with_geometry(pkg)
    if blk is None:
        if recs:
            return ["[gravity_connection_geometry] %d connection record(s) carry 'geometry' but the calc_package has no "
                    "gravity_connection_geometry block -- run python -m steel_engine.gravity_connections <job root>"
                    % len(recs)]
        return []
    out = []
    if not isinstance(blk, dict) or blk.get("schema") != SCHEMA:
        return ["[gravity_connection_geometry] schema is not %s" % SCHEMA]
    if not isinstance(cfg, dict):
        return ["[gravity_connection_geometry] cfg.py could not be loaded, so the block cannot be verified"]
    try:
        ref = gravity_connection_geometry(pkg, cfg, beams=beams)
    except Exception as ex:
        return ["[gravity_connection_geometry] the helper failed (%s)" % ex]
    if ref is None:
        return ["[gravity_connection_geometry] block present but no connection record carries 'geometry' -- the "
                "block must be built from the records"]
    if json.dumps(_strip_source(ref), sort_keys=True) != json.dumps(_strip_source(blk), sort_keys=True):
        diff = [t for t in set(ref.get("by_element", {})) | set((blk.get("by_element") or {}))
                if json.dumps(ref["by_element"].get(t), sort_keys=True)
                != json.dumps((blk.get("by_element") or {}).get(t), sort_keys=True)]
        out.append("[gravity_connection_geometry] the block differs from the helper output (%d element(s) differ, "
                   "e.g. %s) -- rebuild it with python -m steel_engine.gravity_connections <job root>; never edit it"
                   % (len(diff), ", ".join(sorted(diff)[:5]) or "top-level keys"))
    if ref.get("unassigned_ends"):
        out.append("[gravity_connection_geometry] %d released gravity-beam end(s) have no connection record with "
                   "geometry (e.g. %s) -- add 'geometry' to the record that designs them"
                   % (len(ref["unassigned_ends"]), "; ".join(ref["unassigned_ends"][:4])))
    if ref.get("conflicts"):
        out.append("[gravity_connection_geometry] %d beam end(s) are admitted by more than one record (e.g. %s) -- "
                   "narrow the records with geometry element_tags / levels / supports"
                   % (len(ref["conflicts"]), "; ".join(ref["conflicts"][:4])))
    _, S = _engine()
    for c in recs:
        g = c["geometry"]
        sec = str(g.get("section") or c.get("section") or "")
        try:
            d = _num(S.props(sec).get("d"))
        except Exception:
            d = None
        n, p, hp, tp = (_num(g.get(k)) for k in ("n_bolts", "bolt_pitch_in", "plate_depth_in",
                                                 "top_of_plate_below_beam_top_in"))
        dbg = _num(g.get("dbg_in")) if g.get("dbg_in") is not None else ((n - 1) * p if None not in (n, p) else None)
        if dbg is not None and hp is not None and dbg > hp:
            out.append("[connection %s] geometry: bolt group depth %.2f in exceeds the plate depth %.2f in"
                       % (c.get("id", "?"), dbg, hp))
        if d is not None and hp is not None and tp is not None and tp + hp > d:
            out.append("[connection %s] geometry: plate (top %.2f in below the beam top, %.2f in deep) extends below "
                       "the %s (d = %.2f in)" % (c.get("id", "?"), tp, hp, sec, d))
        gp = _num(g.get("gap_in"))
        if gp is not None and gp <= 0:
            out.append("[connection %s] geometry: gap_in must be positive" % c.get("id", "?"))
        if str(g.get("type") or "single_plate") not in TYPES_SHEAR:
            out.append("[connection %s] geometry: type %r is not one of %s" % (c.get("id", "?"), g.get("type"),
                                                                            ", ".join(TYPES_SHEAR)))
    return out


def write_block(root, name=None):
    """Load <root>/cfg.py and <root>/design/calc_package.json, build the block and write it into the package.
    Returns the block (None when no record carries geometry; an existing block is then removed)."""
    path = os.path.join(root, "design", "calc_package.json")
    pkg = json.load(open(path, encoding="utf-8"))
    import types
    src = open(os.path.join(root, "cfg.py"), encoding="utf-8").read()
    _engine()
    m = types.ModuleType("cfg_gravity_conn"); m.__file__ = os.path.join(root, "cfg.py")
    exec(compile(src, m.__file__, "exec"), m.__dict__)
    blk = gravity_connection_geometry(pkg, m.cfg)
    if blk is None:
        pkg.pop("gravity_connection_geometry", None)
    else:
        pkg["gravity_connection_geometry"] = blk
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pkg, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return blk


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python -m steel_engine.gravity_connections <job root>")
        return 2
    blk = write_block(argv[0])
    if blk is None:
        print("[gravity_connections] no connection record carries 'geometry': no block written")
        return 0
    print("[gravity_connections] %d beams exported, %d group(s); unassigned ends %d, conflicts %d"
          % (len(blk["by_element"]), len(blk["by_group"]), len(blk["unassigned_ends"]), len(blk["conflicts"])))
    return 1 if (blk["unassigned_ends"] or blk["conflicts"]) else 0


if __name__ == "__main__":
    sys.exit(main())
