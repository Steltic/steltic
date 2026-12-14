"""Column-base connection design export (schema steltic.base_conn/1, RF-31).

Where a column base is restrained in rotation about a column axis in the analysis model, the base is a moment
connection to the foundation and is designed to the AISC 341-22 D2.6 required strengths (D2.6a axial, D2.6b shear,
D2.6c flexure: the lesser of 1.1RyFyZ/alpha_s of the column and the overstrength moment, the latter only where a
ductile limit state of the base controls). Downstream readers (Steltic Nonlinear) model each fixed axis as an
elastic rotational spring and check every base action as FORCE-controlled against its lower-bound strength:
AISC 342-22 gives no nonlinear modelling parameters or acceptance criteria for column bases (C5.5 gives the PR
end-plate m for linear procedures only), so the base is not a fuse and the column keeps its own hinge.

Engine scope: exposed base plates under I-shaped (W) columns.
  * concrete bearing: AISC 360-22 J8 (Eq. J8-1 / J8-2, phi_c = 0.65) applied as the stress-block bearing stress;
  * base-plate flexure, compression side and tension side: F11-1, Mn = Mp = FyZ <= 1.5FySx per unit width
    (phi_b = 0.90, F1); the cantilever lengths are designer inputs (no engine defaults);
  * anchor-rod tension and shear rupture: J3.7 Eq. J3-1, Table J3.2 threaded parts (Fnt = 0.75Fu, Fnv = 0.450Fu /
    0.563Fu), phi = 0.75; combined tension and shear: J3.8 (Eq. J3-2, J3-3a);
  * column-to-plate weld: J2.4 with Table J2.5 (fillet Fnw = 0.60FEXX, phi = 0.75) and Eq. J2-5 (transverse
    welds, 1.5); CJP welds are controlled by the base metal (Table J2.5);
  * equilibrium: rectangular bearing stress block and the tension rod group (principles of structural mechanics,
    AISC 342-22 C5.3a.3);
  * concrete-governed anchorage (ACI 318 Ch. 17) is NOT in the local corpus: it is exported as not evaluated
    unless the record carries source-backed strengths;
  * the footing / pedestal is out of scope.
Material properties: lower-bound FyL = Fy, FuL = Fu and expected Fye = RyFy, Fue = RtFu (AISC 342-22 A5.2a); Ry and
Rt are recorded by the designer with their basis -- the engine supplies none.
Stiffness: K_theta = MCE / 0.005 rad, AISC 342-22 commentary Eq. C-C5-1 (cited by commentary C5.2b for column bases
"in the absence of more rational analysis"; no design authority), with MCE the expected flexural strength at the
reference axial load, unless the record supplies a tested or user-supplied value with its source (C5.2b standard:
testing or analysis).

Ownership (contract agreed 2026-12-14, jobs/ex8-nl-r1/admin/rf_logs/RF31_base_conn_contract.json):
  * the AGENT records the designed connection in each column-base record (type 'column base plate / anchorage'),
    calc_package connections[i]['geometry'] = {type: 'exposed_base_plate', section, column, plate, rods,
    plate_cantilevers, weld, concrete, anchorage?, required, K_theta_kipin_per_rad?, node_tags?, default_used[]};
  * base_connection_block(pkg, cfg) builds calc_package['base_connections'] from those records and the analysis
    model (every column-base node with a restrained DOF);
  * consistency.check verifies block == helper output, flags fixed bases without a record, D/C above 1.0 and
    missing designer inputs. The block is NOT pipeline-seeded text (it is not in consistency._SEEDED_KEYS).

Usage after the base records are filled:  python -m steel_engine.base_connections <job root>
(or write_block(root)) -- writes the block into design/calc_package.json; the BIM export carries it into
design/bim_package.json as design_context['base_connections'].
"""
from __future__ import annotations

import json
import math
import os
import sys

SCHEMA = "steltic.base_conn/1"
RULE = ("base_connections.base_connection_block: every column-base node (lower node of a column element restrained "
        "by ops.fix) takes the one base record whose section / node_tags admit it; fixity per column axis from the "
        "restrained rotational DOF and the column orientation; strengths by the stress-block equilibrium with the "
        "J8 / F11-1 / J3.7 / J3.8 / J2.4 component limits")
BASE_TYPES = ("exposed_base_plate",)
WELD_TYPES = ("fillet", "cjp_flanges_fillet_web", "cjp")
CJP_TYPES = ("cjp", "cjp_flanges_fillet_web")      # flange welds CJP: the base metal controls (Table J2.5)
UNITS = {"length": "in", "force": "kip", "moment": "kip-in", "stress": "ksi", "rotational_stiffness": "kip-in/rad"}
CLASSIFICATION = (
    "Nonlinear procedures: every column-base connection action (concrete bearing, base-plate flexure, anchor-rod "
    "tension, shear and combined tension-shear, concrete-governed anchorage, column-to-plate weld) is FORCE-controlled: "
    "AISC 342-22 has no nonlinear modelling parameters or acceptance criteria for column bases (C5.5 gives the PR "
    "end-plate m for linear procedures only; ASCE 41-23 7.5.1.1), checked against the lower-bound strength QCL "
    "(C5.4b.1, C5.3b.2); C5.5: anchor-rod limit states governed by the concrete are force-controlled. The base is not "
    "a fuse: the spring is linear elastic with no strength cap and the base hinge stays in the column.")
CLASS_BASIS = "AISC 342-22 C5.4b.1, C5.4b.3, C5.5; ASCE 41-23 7.5.1.1 (no nonlinear acceptance criteria for column bases)"
K_COMMENTARY = "commentary C-C5-1, no design authority"
THETA_C_C5_1 = 0.005        # AISC 342-22 commentary Eq. C-C5-1: K_theta = MCE / 0.005 (retrieved, no design authority)
PHI = {"bearing": 0.65, "flexure": 0.90, "rod": 0.75, "weld": 0.75}   # J8, F1, J3.7 / J3-2, Table J2.5
ALPHA_S = 1.0               # AISC 341-22 D1.2a: alpha_s = 1.0 for LRFD
NOT_IN_CORPUS = "ACI 318 not in corpus"
DUCTILE = ("plate_flexure_compression_side", "plate_flexure_tension_side")   # yielding limit states (F11-1)
_N_GRID = 9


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


def _r(x, nd=2):
    return None if x is None else round(float(x), nd)


def _engine():
    if _here() not in sys.path:
        sys.path.insert(0, _here())
    import engine3d as E
    import sections as S
    return E, S


# ------------------------------------------------------------------------------------------------ model bases
def model_bases(cfg, info=None):
    """Column-base nodes of the built model: [{node, column_tag, section, xyz, strong_dir, dofs, H}] -- the lower node of
    every column element that ops.fix restrains in at least one DOF. `info` is an engine3d.build() result whose
    OpenSees domain is still current (built here when None)."""
    E, _ = _engine()
    import openseespy.opensees as ops
    if info is None:
        info = E.build(cfg, "Linear")
    col_dir = info.get("col_dir") or {}
    fixed = set(ops.getFixedNodes())
    out, seen = [], set()
    for e in info.get("ele") or []:
        if str(e[1]).lower() not in ("col", "column"):
            continue
        tag, sec, n1, n2 = e[0], e[2], e[3], e[4]
        try:
            a, b = ops.nodeCoord(n1), ops.nodeCoord(n2)
        except Exception:
            continue
        lo, hi = (n1, n2) if a[2] <= b[2] else (n2, n1)
        if lo not in fixed or lo in seen:
            continue
        seen.add(lo)
        xyz = ops.nodeCoord(lo)
        H = math.dist(a, b)
        out.append(dict(node=lo, column_tag=tag, section=str(sec), xyz=[round(float(v), 3) for v in xyz],
                        strong_dir=col_dir.get(tag), dofs=sorted(int(d) for d in ops.getFixedDOFs(lo)), H=H))
    return out


def _dof_map(strong_dir):
    if strong_dir == "X":
        return {"strong": 5, "weak": 4}      # web in the XZ plane: strong-axis bending about global Y
    if strong_dir == "Y":
        return {"strong": 4, "weak": 5}
    return None


def _fixity(base):
    dm = _dof_map(base["strong_dir"])
    dofs = set(base["dofs"])
    if dm is None:
        both = {4, 5} <= dofs
        none = not ({4, 5} & dofs)
        if both or none:
            f = "fixed" if both else "pinned"
            return {"strong": f, "weak": f}, None
        return None, None
    return {ax: ("fixed" if dm[ax] in dofs else "pinned") for ax in ("strong", "weak")}, dm


# ------------------------------------------------------------------------------------------------ records
def is_base_record(c):
    if not isinstance(c, dict):
        return False
    g = c.get("geometry")
    if isinstance(g, dict) and str(g.get("type", "")) in BASE_TYPES:
        return True
    return "column base" in str(c.get("type", "")).lower() or str(c.get("id", "")).startswith("conn-base")


def records_with_geometry(pkg):
    return [c for c in (pkg.get("connections") or []) if is_base_record(c) and isinstance(c.get("geometry"), dict)]


def _admits(rec, base):
    g = rec["geometry"]
    sec = str(g.get("section") or rec.get("section") or "")
    if sec.upper() != base["section"].upper():
        return False
    tags = g.get("node_tags")
    if tags is not None and str(base["node"]) not in {str(t) for t in tags}:
        return False
    return True


# ------------------------------------------------------------------------------------------------ materials
def _materials(g, dflt, missing):
    """{'lower': {...}, 'expected': {...}} stresses (ksi) per AISC 342-22 A5.2a: lower-bound = specified, expected =
    Ry Fy / Rt Fu with the designer's recorded Ry, Rt (none supplied by the engine)."""
    pl, rd, wd, cc, col = (g.get(k) or {} for k in ("plate", "rods", "weld", "concrete", "column"))
    out = {"lower": {}, "expected": {}}
    Fy_p, Ry_p = _num(pl.get("Fy_ksi")), _num(pl.get("Ry"))
    Fu_r, Rt_r = _num(rd.get("Fu_ksi")), _num(rd.get("Rt"))
    for k, v in (("plate.Fy_ksi", Fy_p), ("plate.Ry", Ry_p), ("rods.Fu_ksi", Fu_r), ("rods.Rt", Rt_r)):
        if v is None:
            missing.append(k)
    fc = _num(cc.get("fc_ksi"))
    if fc is None:
        missing.append("concrete.fc_ksi")
    cf = _num(cc.get("expected_factor"))
    if cf is None:
        cf = 1.0; dflt.append("concrete.expected_factor")
    a21 = _num(cc.get("A2_over_A1"))
    if a21 is None:
        a21 = 1.0; dflt.append("concrete.A2_over_A1")
    a21 = max(a21, 1.0)
    FEXX = _num(wd.get("FEXX_ksi"))
    wtype = str(wd.get("type") or "fillet")
    if FEXX is None and wtype not in CJP_TYPES:
        missing.append("weld.FEXX_ksi")
    for lvl, ry, rt, cfac in (("lower", 1.0, 1.0, 1.0), ("expected", Ry_p, Rt_r, cf)):
        out[lvl] = dict(Fy_plate=(Fy_p * ry) if None not in (Fy_p, ry) else None,
                        Fu_rod=(Fu_r * rt) if None not in (Fu_r, rt) else None,
                        fc=(fc * cfac) if fc is not None else None, FEXX=FEXX,
                        Fy_col=None)
    # J8: bearing stress 0.85 f'c sqrt(A2/A1) <= 1.7 f'c (Eq. J8-1 when A2/A1 = 1)
    for lvl in out:
        f = out[lvl]["fc"]
        out[lvl]["fp"] = None if f is None else min(0.85 * f * math.sqrt(a21), 1.7 * f)
    Fy_c, Ry_c = _num(col.get("Fy_ksi")), _num(col.get("Ry"))
    if None not in (Fy_c, Ry_c):
        out["lower"]["Fy_col"], out["expected"]["Fy_col"] = Fy_c, Ry_c * Fy_c
    if Fy_c is None:
        missing.append("column.Fy_ksi")
    if Ry_c is None:
        missing.append("column.Ry")
    return out, dict(A2_over_A1=a21, Fy_col=Fy_c, Ry_col=Ry_c, weld_type=wtype)


# ------------------------------------------------------------------------------------------------ mechanics
class _Axis:
    """Stress-block model of one bending axis (lengths in, forces kip)."""

    def __init__(self, L, W, f, n_t, m, x, b_t, t):
        self.L, self.W, self.f, self.n_t, self.m, self.x, self.b_t, self.t = L, W, f, n_t, m, x, b_t, t

    def sigma_plate(self, R, Fy):
        """Bearing stress (ksi) at which the compression-side plate cantilever m reaches FyZ per unit width (F11-1;
        Z = t^2/4 and 1.5 S = t^2/4 per unit width, so the 1.5FySx cap does not reduce it)."""
        mp = Fy * self.t ** 2 / 4.0
        r = R / self.W
        if r * self.m <= mp:
            return math.inf
        s_long = 2.0 * mp / self.m ** 2                        # block longer than m
        s_short = r * r / (2.0 * (r * self.m - mp))            # block shorter than m
        Y_long = R / (s_long * self.W)
        return s_long if Y_long >= self.m else s_short

    def moment(self, P, T, sigma):
        """M about the plate centre for axial P (compression +), rod-group tension T and bearing stress sigma; None if
        the block does not fit (Y beyond the tension rods or the plate)."""
        R = P + T
        if R <= 0:
            return None
        Y = R / (sigma * self.W)
        if Y > self.L or (T > 0 and Y > self.L / 2.0 + self.f):
            return None
        return R * (self.L - Y) / 2.0 + T * self.f

    def capacity(self, P, T_cap, sig_fn):
        """max_T M with 0 <= T <= T_cap (T_cap may be inf) and sigma = sig_fn(R). Returns (M, T*, sigma*)."""
        best = (0.0, 0.0, None)
        T_lo = max(0.0, -P) + 1e-9
        T_geo = self._t_geo(P, sig_fn)
        T_hi = min(T_cap, T_geo) if T_geo is not None else T_cap
        if not math.isfinite(T_hi):
            return best
        if T_hi < T_lo:
            if P > 0:
                s = sig_fn(P)
                M0 = self.moment(P, 0.0, s)
                return (M0, 0.0, s) if M0 is not None else best
            return best
        pts = [T_lo + (T_hi - T_lo) * i / 120.0 for i in range(121)]
        if P > 0:
            pts = [0.0] + pts
        for T in pts:
            s = sig_fn(P + T)
            M = self.moment(P, T, s)
            if M is not None and M > best[0]:
                best = (M, T, s)
        # golden-section refinement around the grid optimum
        if best[2] is not None and T_hi > T_lo:
            h = (T_hi - T_lo) / 120.0
            a, b = max(T_lo, best[1] - h), min(T_hi, best[1] + h)
            g = (math.sqrt(5) - 1) / 2
            for _ in range(40):
                c, d = b - g * (b - a), a + g * (b - a)
                Mc = self.moment(P, c, sig_fn(P + c)) or 0.0
                Md = self.moment(P, d, sig_fn(P + d)) or 0.0
                if Mc >= Md:
                    b = d
                else:
                    a = c
            T = (a + b) / 2
            s = sig_fn(P + T)
            M = self.moment(P, T, s)
            if M is not None and M > best[0]:
                best = (M, T, s)
        return best

    def _t_geo(self, P, sig_fn):
        """Largest T for which the block stays inside L/2 + f (bisection)."""
        lim = self.L / 2.0 + self.f
        def Y(T):
            R = P + T
            return R / (sig_fn(R) * self.W) if R > 0 else 0.0
        lo, hi = max(0.0, -P), max(1.0, abs(P)) * 4.0
        for _ in range(60):
            if Y(hi) > lim:
                break
            hi *= 2.0
        else:
            return None
        for _ in range(80):
            mid = (lo + hi) / 2
            if Y(mid) > lim:
                hi = mid
            else:
                lo = mid
        return lo


def _weld_moment(axis, wtype, w, FEXX, sec, P, Fn_scale=1.0):
    """Column-to-plate weld moment strength (kip-in) about `axis` at axial P (compression +): fillet welds per J2.4 /
    Table J2.5 (Fnw = 0.60FEXX, throat 0.707w) with the Eq. J2-5 transverse factor 1.5; compression relief ignored,
    uplift added. Strong axis: tension-flange weld lines (2bf - tw) at lever arm d - tf. Weak axis: elastic weld-group
    section modulus of the flange lines about the web axis. CJP: None (base metal controls, Table J2.5)."""
    if wtype in CJP_TYPES or FEXX is None or w is None:
        return None
    d, bf, tf, tw, A = sec["d"], sec["bf"], sec["tf"], sec["tw"], sec["A"]
    q = 0.60 * FEXX * Fn_scale * 0.707 * w * 1.5               # kip/in of transverse fillet
    up = max(0.0, -P)
    if axis == "strong":
        L_tf = 2.0 * bf - tw
        return max(0.0, (q * L_tf - up * bf * tf / A) * (d - tf))
    L_tot = 4.0 * bf - 2.0 * tw
    I_w = 2.0 * (bf ** 3 / 12.0 + (bf ** 3 - tw ** 3) / 12.0)
    S_w = I_w / (bf / 2.0)
    return max(0.0, (q - up / L_tot) * S_w)


# ------------------------------------------------------------------------------------------------ one node
def _axis_geom(g, axis, plate, sec, missing):
    rods = g.get("rods") or {}
    lay = ((rods.get("layout") or {}).get(axis)) or {}
    cant = ((g.get("plate_cantilevers") or {}).get(axis)) or {}
    N, B, t = (_num(plate.get(k)) for k in ("N_in", "B_in", "t_in"))
    L, W = (N, B) if axis == "strong" else (B, N)
    vals = dict(L=L, W=W, t=t, f=_num(lay.get("f_in")), n_t=_num(lay.get("n_tension")),
                m=_num(cant.get("m_in")), x=_num(cant.get("x_in")), b_t=_num(cant.get("b_t_in")))
    for k, src in (("f", "rods.layout.%s.f_in"), ("n_t", "rods.layout.%s.n_tension"),
                   ("m", "plate_cantilevers.%s.m_in"), ("x", "plate_cantilevers.%s.x_in"),
                   ("b_t", "plate_cantilevers.%s.b_t_in")):
        if vals[k] is None:
            missing.append(src % axis)
    return vals


def _design_node(rec, base, fix, S, info_note):
    g = rec["geometry"]
    dflt = [str(f) for f in (g.get("default_used") or [])]
    missing = []
    try:
        sec = S.props(base["section"])
    except Exception:
        sec = {}
    if not all(_num(sec.get(k)) for k in ("d", "bf", "tf", "tw", "A", "Zx", "Zy")):
        return {"status": "unsupported_shape", "reason": "column section %s has no I-shape (d, bf, tf, tw, Zx, Zy) "
                "properties; the engine designs exposed base plates under W columns only" % base["section"]}, []
    plate, rods, wd = (g.get(k) or {} for k in ("plate", "rods", "weld"))
    mats, mx = _materials(g, dflt, missing)
    dia = _num(rods.get("dia_in"))
    n_total = _num(rods.get("n_total"))
    for k, v in (("rods.dia_in", dia), ("rods.n_total", n_total), ("plate.N_in", _num(plate.get("N_in"))),
                 ("plate.B_in", _num(plate.get("B_in"))), ("plate.t_in", _num(plate.get("t_in")))):
        if v is None:
            missing.append(k)
    w = _num(wd.get("w_in"))
    if mx["weld_type"] not in WELD_TYPES:
        missing.append("weld.type (one of %s)" % ", ".join(WELD_TYPES))
    if w is None and mx["weld_type"] not in CJP_TYPES:
        missing.append("weld.w_in")
    axes_fixed = [a for a in ("strong", "weak") if fix[a] == "fixed"]
    geo = {a: _axis_geom(g, a, plate, sec, missing) for a in axes_fixed}
    req = g.get("required") or {}
    Pcases = [p for p in (_num(v) for v in (req.get("Pu_cases_kip") or [])) if p is not None]
    if not Pcases:
        missing.append("required.Pu_cases_kip")
    if missing:
        return {"status": "incomplete_record", "missing": sorted(set(missing))}, sorted(set(dflt))
    Ab = math.pi * dia ** 2 / 4.0
    thr_x = bool(rods.get("threads_excluded"))
    fnv_c = 0.563 if thr_x else 0.450                                   # Table J3.2 threaded parts
    anch = g.get("anchorage") if isinstance(g.get("anchorage"), dict) else None
    anch_ok = bool(anch and anch.get("source") and any(_num(anch.get(k)) is not None for k in
                                                       ("tension_nominal_kip", "shear_nominal_kip")))
    P_ref = _num(g.get("P_ref_kip"))
    if P_ref is None:
        P_ref = Pcases[0]
    Kov = g.get("K_theta_kipin_per_rad") if isinstance(g.get("K_theta_kipin_per_rad"), dict) else {}
    lb, ex = mats["lower"], mats["expected"]
    out_axes, comps, design_axes = {}, [], {}
    shear_rows = {}
    H = base["H"]
    for a in axes_fixed:
        gv = geo[a]
        ax = _Axis(gv["L"], gv["W"], gv["f"], gv["n_t"], gv["m"], gv["x"], gv["b_t"], gv["t"])
        Z = sec["Zx"] if a == "strong" else sec["Zy"]

        def level(mat, phi=None):
            """tension limits (kip, rod group), bearing stress and plate Fy at one level; phi=PHI gives design values."""
            ph = phi or {}
            Ts = {"anchor_rod_tension": ax.n_t * 0.75 * mat["Fu_rod"] * Ab * ph.get("rod", 1.0),          # J3-1, Table J3.2
                  "plate_flexure_tension_side": (mat["Fy_plate"] * ph.get("flexure", 1.0)) * ax.t ** 2 / 4.0
                  * ax.b_t / ax.x}                                                                     # F11-1 per unit width
            if anch_ok and _num(anch.get("tension_nominal_kip")) is not None:
                tn = _num(anch.get("tension_design_kip") if phi else anch.get("tension_nominal_kip"))
                if tn is not None:
                    Ts["anchor_concrete_tension"] = tn
            return Ts, mat["fp"] * ph.get("bearing", 1.0), mat["Fy_plate"] * ph.get("flexure", 1.0)

        def conn_M(P, mat, phi=None):
            Ts, fp, Fyp = level(mat, phi)
            sig = lambda R: min(fp, ax.sigma_plate(R, Fyp))
            Tcap = min(Ts.values())
            M, Tst, s = ax.capacity(P, Tcap, sig)
            Mw = _weld_moment(a, mx["weld_type"], w, mat["FEXX"], sec, P, (phi or {}).get("weld", 1.0))
            gov = None
            if s is not None:
                if Tst >= Tcap * 0.995:
                    gov = min(Ts, key=Ts.get)
                else:
                    gov = "concrete_bearing" if s >= fp * 0.999 else "plate_flexure_compression_side"
            if Mw is not None and Mw < M:
                M, gov = Mw, "weld"
            return M, gov, dict(Ts=Ts, fp=fp, Fyp=Fyp, sig=sig, T=Tst, sigma=s)

        def comp_M(P, mat):
            """base moment at P when each flexural component alone limits (tension components with the compression
            side at its strength; compression components with the tension side unlimited)."""
            Ts, fp, Fyp = level(mat)
            sig_eff = lambda R: min(fp, ax.sigma_plate(R, Fyp))
            res = {k: ax.capacity(P, Tk, sig_eff)[0] for k, Tk in Ts.items()}
            res["concrete_bearing"] = ax.capacity(P, math.inf, lambda R: fp)[0]
            res["plate_flexure_compression_side"] = ax.capacity(P, math.inf, lambda R: ax.sigma_plate(R, Fyp))[0]
            Mw = _weld_moment(a, mx["weld_type"], w, mat["FEXX"], sec, P)
            res["weld"] = Mw if Mw is not None else (Z * mat["Fy_col"])
            return res

        def M_upper(P):
            T_full = ax.n_t * 0.75 * ex["Fu_rod"] * Ab                     # full expected rod tension (C5.4b.3)
            return ax.capacity(P, T_full, lambda R: ex["fp"])[0]

        M_lb, gov_lb, st_lb = conn_M(P_ref, lb)
        M_ex, gov_ex, st_ex = conn_M(P_ref, ex)
        Mup = M_upper(P_ref)
        cm_lb, cm_ex = comp_M(P_ref, lb), comp_M(P_ref, ex)
        # M-P grid from net uplift to 0.8 x the lower-bound bearing axial strength
        Pmin, Pmax = -0.9 * min(st_lb["Ts"].values()), 0.8 * lb["fp"] * ax.L * ax.W
        grid = sorted(set([_r(Pmin + (Pmax - Pmin) * i / (_N_GRID - 1), 1) for i in range(_N_GRID)] + [_r(P_ref, 1)]))
        MP = [[p, _r(conn_M(p, lb)[0], 1), _r(conn_M(p, ex)[0], 1), _r(M_upper(p), 1)] for p in grid]
        # stiffness
        ov = Kov.get(a) if isinstance(Kov.get(a), dict) else None
        if ov and _num(ov.get("value")) is not None and ov.get("source"):
            K = _num(ov["value"]); kind = "tested" if str(ov.get("basis", "")).lower().startswith("test") else "user_supplied"
            ksrc = "record: %s" % ov["source"]
            kov = {"value": K, "basis": ov.get("basis"), "source": ov.get("source")}
        else:
            K = M_ex / THETA_C_C5_1; kind = "commentary_C-C5-1"; ksrc = K_COMMENTARY; kov = None
        # design (LRFD) at the Pu cases
        Ry_c, Fy_c = mx["Ry_col"], mx["Fy_col"]
        Mu1 = 1.1 * Ry_c * Fy_c * Z / ALPHA_S
        Mom = _num(((req.get("Mu_omega_kipin") or {}).get(a)))
        cases = []
        for Pu in Pcases:
            phiM, gov_d, st_d = conn_M(Pu, lb, PHI)
            cases.append({"Pu_kip": _r(Pu, 1), "phiMn_kipin": _r(phiM, 1), "governing_component": gov_d,
                          "rod_group_tension_kip": None})
        gov_design = min(cases, key=lambda c: c["phiMn_kipin"] or 0.0)["governing_component"]
        if Mom is not None and Mom < Mu1 and gov_design in DUCTILE:
            Mu, Mu_basis = Mom, "AISC 341-22 D2.6c(b)(2): overstrength moment; a ductile limit state (%s) controls" % gov_design
        else:
            Mu, Mu_basis = Mu1, ("AISC 341-22 D2.6c(b)(1): 1.1RyFyZ/alpha_s of the column (Ry %.2f, Fy %.1f ksi, Z %.1f in3, "
                                 "alpha_s = 1.0 LRFD)" % (Ry_c, Fy_c, Z))
            if Mom is not None and Mom < Mu1:
                Mu_basis += "; D2.6c(b)(2) not used: the governing limit state (%s) is not a ductile one" % gov_design
        for c in cases:
            c["DC"] = _r(Mu / c["phiMn_kipin"], 3) if c["phiMn_kipin"] else None
            if not c["phiMn_kipin"]:
                c["note"] = "no flexural design strength at this Pu (the uplift exceeds the tension components)"
            # rod-group tension at the design moment (stress block with the design bearing stress)
            _, _, stp = conn_M(c["Pu_kip"], lb, PHI)
            Tr = _rod_tension(ax, Mu, c["Pu_kip"], stp["sig"])
            c["rod_group_tension_kip"] = _r(Tr, 1) if math.isfinite(Tr) else None
        DC = max((c["DC"] for c in cases if c["DC"] is not None), default=None)
        # shear (D2.6b) in the bending direction of this axis
        Vb1 = 2.0 * Ry_c * Fy_c * Z / (ALPHA_S * H)
        Vom = _num(((req.get("Vu_omega_kip") or {}).get(a)))
        Vu = min(Vb1, Vom) if Vom is not None else Vb1
        vb = "AISC 341-22 D2.6b(b)(1) 2RyFyZ/(alpha_s H), H = %.1f in" % H if Vu == Vb1 else "AISC 341-22 D2.6b(b)(2) overstrength shear"
        if not g.get("d26b_c_exempt"):
            Vc = 0.7 * Fy_c * Z / (ALPHA_S * H)
            if Vc > Vu:
                Vu, vb = Vc, "AISC 341-22 D2.6b(c) minimum 0.7FyZ/(alpha_s H), H = %.1f in" % H
        else:
            vb += "; D2.6b(c) exempt: %s" % g.get("d26b_c_exempt")
        shear_rows[a] = (Vu, vb, cases)
        out_axes[a] = {
            "P_ref_kip": _r(P_ref, 1),
            "K_rot_kipin_per_rad": _r(K, 0), "K_basis_kind": kind, "K_source": ksrc, "K_rot_override": kov,
            "MCE_used_kipin": _r(M_ex, 1),
            "K_basis": ("K_theta = MCE/0.005 = %.0f/0.005 (AISC 342-22 commentary Eq. C-C5-1, cited by commentary C5.2b for "
                        "column bases; no design authority), MCE = expected flexural strength at P_ref = %.1f kip"
                        % (M_ex, P_ref)) if kind == "commentary_C-C5-1" else
                       ("%s value %.0f kip-in/rad, %s (AISC 342-22 C5.2b: testing or analysis)" % (kind, K, kov["source"])),
            "M_expected_kipin": _r(M_ex, 1), "M_lower_kipin": _r(M_lb, 1), "M_upper_kipin": _r(Mup, 1),
            "governing_component": gov_lb,
            "M_P": MP, "M_P_columns": ["P_kip", "M_lower_kipin", "M_expected_kipin", "M_upper_kipin"],
            "stress_block": {"N_in": _r(ax.L, 3), "f_in": _r(ax.f, 3), "n_tension": int(ax.n_t),
                             "q_lower_kip_per_in": _r((st_lb["sigma"] or lb["fp"]) * ax.W, 2),
                             "q_expected_kip_per_in": _r((st_ex["sigma"] or ex["fp"]) * ax.W, 2)},
            "design_check": {"Mu_kipin": _r(Mu, 1), "Mu_basis": Mu_basis, "cases": cases, "DC": DC},
        }
        for k in sorted(set(cm_lb) | set(cm_ex)):
            comps.append(_flex_comp(k, a, cm_lb.get(k), cm_ex.get(k), st_lb, st_ex, ax, lb, ex, Ab, mx, w, sec, P_ref,
                                    anch if k == "anchor_concrete_tension" else None))
        if not any(c["name"] == "anchor_concrete_tension" and c["axis"] == a for c in comps):
            comps.append(_not_evaluated("anchor_concrete_tension", a, "anchor_concrete_tension",
                                        "concrete breakout / pullout / side-face blowout of the tension rods (ACI 318 Ch. 17)"))
    # shear components (base shear, kip) and J3.8 per axis
    Vn_lb = n_total * fnv_c * lb["Fu_rod"] * Ab
    Vn_ex = n_total * fnv_c * ex["Fu_rod"] * Ab
    comps.append({"name": "anchor_rod_shear", "axis": "shear", "action": "anchor_shear",
                  "limit_state": "shear rupture of the anchor rods (threads %s)" % ("excluded" if thr_x else "not excluded"),
                  "clause": "AISC 360-22 J3.7 Eq. J3-1, Table J3.2 threaded parts Fnv = %.3fFu" % fnv_c,
                  "governed_by_concrete": False, "classification": "force", "classification_basis": CLASS_BASIS,
                  "status": "evaluated",
                  "Q_lower_bound": {"value": _r(Vn_lb, 1), "unit": "kip"}, "Q_expected": {"value": _r(Vn_ex, 1), "unit": "kip"},
                  "Q_design": {"phi": PHI["rod"], "value": _r(PHI["rod"] * Vn_lb, 1), "unit": "kip"}})
    if anch_ok and _num(anch.get("shear_nominal_kip")) is not None:
        comps.append({"name": "anchor_concrete_shear", "axis": "shear", "action": "anchor_concrete_shear",
                      "limit_state": "concrete-governed anchor shear", "clause": str(anch.get("source")),
                      "governed_by_concrete": True, "classification": "force", "classification_basis": CLASS_BASIS,
                      "status": "evaluated",
                      "Q_lower_bound": {"value": _r(_num(anch["shear_nominal_kip"]), 1), "unit": "kip"},
                      "Q_expected": {"value": _r(_num(anch["shear_nominal_kip"]), 1), "unit": "kip"},
                      "Q_design": {"phi": None, "value": _r(_num(anch.get("shear_design_kip")), 1), "unit": "kip"}})
    else:
        comps.append(_not_evaluated("anchor_concrete_shear", "shear", "anchor_concrete_shear",
                                    "concrete breakout / pryout of the anchors in shear (ACI 318 Ch. 17)"))
    Fnt_lb, Fnt_ex = 0.75 * lb["Fu_rod"] * Ab, 0.75 * ex["Fu_rod"] * Ab
    Fnv_lb, Fnv_ex = fnv_c * lb["Fu_rod"] * Ab, fnv_c * ex["Fu_rod"] * Ab
    shear_check = {}
    j38_design = {}
    for a, (Vu, vb, cases) in shear_rows.items():
        phiVn = PHI["rod"] * Vn_lb
        if anch_ok and _num(anch.get("shear_design_kip")) is not None:
            phiVn = min(phiVn, _num(anch["shear_design_kip"]))
        frv = Vu / (n_total * Ab)
        Fnt_s, Fnv_s = 0.75 * lb["Fu_rod"], fnv_c * lb["Fu_rod"]
        Fpnt = min(1.3 * Fnt_s - Fnt_s / (PHI["rod"] * Fnv_s) * frv, Fnt_s)      # J3-3a (LRFD)
        n_t = geo[a]["n_t"]
        rows = []
        for c in cases:
            cap = PHI["rod"] * max(Fpnt, 0.0) * Ab                              # J3-2
            if c["rod_group_tension_kip"] is None:
                rows.append({"Pu_kip": c["Pu_kip"], "Tu_per_rod_kip": None, "frv_ksi": _r(frv, 2),
                             "Fnt_prime_ksi": _r(Fpnt, 2), "phiRn_per_rod_kip": _r(cap, 2), "DC": None,
                             "note": "Mu exceeds the stress-block capacity at this Pu (see the flexure D/C)"})
                continue
            T_rod = c["rod_group_tension_kip"] / n_t
            rows.append({"Pu_kip": c["Pu_kip"], "Tu_per_rod_kip": _r(T_rod, 2), "frv_ksi": _r(frv, 2),
                         "Fnt_prime_ksi": _r(Fpnt, 2), "phiRn_per_rod_kip": _r(cap, 2),
                         "DC": _r(T_rod / cap, 3) if cap > 0 else None})
        dcv = max([r["DC"] for r in rows if r["DC"] is not None] + [frv / (PHI["rod"] * Fnv_s)])
        j38_design[a] = {"rows": rows, "DC": _r(dcv, 3)}
        shear_check[a] = {"Vu_kip": _r(Vu, 1), "Vu_basis": vb, "phiVn_kip": _r(phiVn, 1),
                          "DC": _r(Vu / phiVn, 3) if phiVn > 0 else None,
                          "concrete_anchorage": "evaluated" if (anch_ok and _num(anch.get("shear_design_kip")) is not None)
                          else "not_evaluated (%s)" % NOT_IN_CORPUS}
    comps.append({"name": "anchor_rod_tension_shear", "axis": "both", "action": "anchor_tension_shear",
                  "limit_state": "combined tension and shear per rod (bearing-type)",
                  "clause": "AISC 360-22 J3.8 (Eq. J3-2, J3-3a), Table J3.2 threaded parts",
                  "governed_by_concrete": False, "classification": "force", "classification_basis": CLASS_BASIS,
                  "status": "evaluated",
                  "Fnt_kip_per_rod": {"lower_bound": _r(Fnt_lb, 2), "expected": _r(Fnt_ex, 2)},
                  "Fnv_kip_per_rod": {"lower_bound": _r(Fnv_lb, 2), "expected": _r(Fnv_ex, 2)},
                  "phi": PHI["rod"], "Ab_in2": _r(Ab, 4), "n_total": int(n_total),
                  "interaction": "Rn = F'nt Ab (J3-2); F'nt = 1.3Fnt - Fnt/(phi Fnv) frv <= Fnt (J3-3a, LRFD as printed); "
                                 "values above are nominal (no phi); V shared equally by n_total rods; rod tension from "
                                 "the stress block (axes.<axis>.stress_block)",
                  "Q_lower_bound": {"value": _r(Fnt_lb, 2), "unit": "kip per rod (Fnt Ab, no shear)"},
                  "Q_expected": {"value": _r(Fnt_ex, 2), "unit": "kip per rod (Fnt Ab, no shear)"},
                  "Q_design": {"phi": PHI["rod"], "value": _r(PHI["rod"] * Fnt_lb, 2), "unit": "kip per rod"},
                  "design_check": j38_design})
    entry = {"status": "designed", "connection_id": rec.get("id"),
             "geometry": _norm_geometry(g, geo, mx, Ab, info_note),
             "axes": out_axes, "components": comps, "shear_check": shear_check,
             "default_used": sorted(set(dflt)),
             "not_evaluated": sorted(set(
                 ["footing / pedestal (out of scope)"] +
                 ([] if anch_ok else ["concrete-governed anchorage in tension and shear (%s)" % NOT_IN_CORPUS])))}
    return entry, sorted(set(dflt))


def _rod_tension(ax, M, P, sig_fn):
    """Rod-group tension for (M, P) from the stress block (contract closed form, iterated on sigma(R))."""
    if M <= 0:
        return 0.0
    T = 0.0
    for _ in range(60):
        q = sig_fn(max(P + T, 1e-9)) * ax.W
        if P > 0 and M <= P * (ax.L - P / q) / 2.0:
            return 0.0
        a = ax.L / 2.0 + ax.f
        disc = a * a - 2.0 * (M + P * ax.f) / q
        if disc < 0:
            return math.inf
        Y = a - math.sqrt(disc)
        Tn = q * Y - P
        if abs(Tn - T) < 1e-6:
            return max(Tn, 0.0)
        T = Tn
    return max(T, 0.0)


def _flex_comp(k, a, Mlb, Mex, st_lb, st_ex, ax, lb, ex, Ab, mx, w, sec, P_ref, anch):
    meta = {
        "anchor_rod_tension": ("anchor_tension", "tension rupture of the anchor rods",
                               "AISC 360-22 J3.7 Eq. J3-1, Table J3.2 threaded parts Fnt = 0.75Fu", False,
                               "kip (rod group, %d rods)" % int(ax.n_t), PHI["rod"]),
        "plate_flexure_tension_side": ("flexure", "base-plate yielding on the tension side (rod line to x)",
                                       "AISC 360-22 F11.1 Eq. F11-1 per unit width over b_t", False,
                                       "kip (rod-group force)", PHI["flexure"]),
        "plate_flexure_compression_side": ("flexure", "base-plate yielding on the compression side (cantilever m)",
                                           "AISC 360-22 F11.1 Eq. F11-1 per unit width", False,
                                           "ksi (bearing stress at plate yield, block longer than m)", PHI["flexure"]),
        "concrete_bearing": ("bearing", "concrete bearing under the stress block",
                             "AISC 360-22 J8 Eq. J8-1 / J8-2 (0.85f'c sqrt(A2/A1) <= 1.7f'c)", True, "ksi", PHI["bearing"]),
        "weld": ("weld", "column-to-plate fillet weld rupture",
                 "AISC 360-22 J2.4, Table J2.5 (Fnw = 0.60FEXX), Eq. J2-5 (1.5, transverse)", False, "kip-in", PHI["weld"]),
        "anchor_concrete_tension": ("anchor_concrete_tension", "concrete-governed anchor tension",
                                    str((anch or {}).get("source")), True, "kip (rod group)", None),
    }[k]
    action, ls, clause, conc, unit, phi = meta
    if k == "weld" and mx["weld_type"] in CJP_TYPES:
        ls = "CJP flange welds: strength controlled by the base metal; column plastic moment FyZ (lower) / RyFyZ (expected)"
        clause, phi = "AISC 360-22 Table J2.5 (CJP groove welds)", PHI["flexure"]
    if k == "anchor_rod_tension" or k == "plate_flexure_tension_side":
        ql, qe = st_lb["Ts"].get(k), st_ex["Ts"].get(k)
    elif k == "anchor_concrete_tension":
        ql = qe = st_lb["Ts"].get(k)
    elif k == "concrete_bearing":
        ql, qe = lb["fp"], ex["fp"]
    elif k == "plate_flexure_compression_side":
        ql, qe = 2.0 * lb["Fy_plate"] * ax.t ** 2 / 4.0 / ax.m ** 2, 2.0 * ex["Fy_plate"] * ax.t ** 2 / 4.0 / ax.m ** 2
    else:
        ql, qe = Mlb, Mex
    d = {"name": k, "axis": a, "action": action, "limit_state": ls, "clause": clause, "governed_by_concrete": conc,
         "classification": "force", "classification_basis": CLASS_BASIS, "status": "evaluated",
         "Q_lower_bound": {"value": _r(ql, 2), "unit": unit}, "Q_expected": {"value": _r(qe, 2), "unit": unit},
         "Q_design": {"phi": phi, "value": _r(phi * ql, 2) if (phi and ql is not None) else None, "unit": unit},
         "M_lower_kipin": _r(Mlb, 1), "M_expected_kipin": _r(Mex, 1), "P_ref_kip": _r(P_ref, 1)}
    return d


def _not_evaluated(name, axis, action, ls):
    return {"name": name, "axis": axis, "action": action, "limit_state": ls, "clause": "ACI 318-19 Ch. 17",
            "governed_by_concrete": True, "classification": "force",
            "classification_basis": CLASS_BASIS + "; C5.5: anchor-rod limit states governed by the concrete",
            "status": "not_evaluated", "reason": NOT_IN_CORPUS,
            "Q_lower_bound": None, "Q_expected": None, "Q_design": None}


def _norm_geometry(g, geo, mx, Ab, note):
    keep = ("type", "section", "plate", "rods", "weld", "concrete", "column", "anchorage", "plate_cantilevers")
    out = {k: g[k] for k in keep if k in g}
    out["A2_over_A1_used"] = mx["A2_over_A1"]
    out["rod_Ab_in2"] = round(Ab, 4)
    out["axes"] = {a: {k: _r(v, 3) for k, v in gv.items()} for a, gv in geo.items()}
    return out


# ------------------------------------------------------------------------------------------------ block
def base_connection_block(pkg, cfg, info=None, bases=None):
    """The calc_package['base_connections'] block (schema steltic.base_conn/1), or None when no base record carries
    'geometry'. `bases` (model_bases output) avoids a rebuild."""
    recs = records_with_geometry(pkg)
    if not recs:
        return None
    _, S = _engine()
    bases = model_bases(cfg, info) if bases is None else bases
    by_node, unassigned, conflicts = {}, [], []
    cache = {}
    for b in bases:
        fix, dm = _fixity(b)
        ent = {"column_tag": b["column_tag"], "column_section": b["section"], "xyz_in": b["xyz"],
               "strong_dir": b["strong_dir"], "dof_map": dm, "fixity": fix}
        if fix is None:
            ent.update(status="unknown_orientation", connection_id=None,
                       reason="one rotational DOF is restrained but the column orientation is unknown (build the "
                              "column with engine3d.add_column)")
            by_node[str(b["node"])] = ent
            continue
        if "fixed" not in fix.values():
            ent.update(status="pinned", connection_id=None)
            by_node[str(b["node"])] = ent
            continue
        m = [r for r in recs if _admits(r, b)]
        if len(m) > 1:
            conflicts.append("%s (%s): %s" % (b["node"], b["section"], ", ".join(str(r.get("id")) for r in m)))
        if not m:
            unassigned.append("%s (%s at %s)" % (b["node"], b["section"], b["xyz"]))
            ent.update(status="no_record", connection_id=None)
            by_node[str(b["node"])] = ent
            continue
        key = (id(m[0]), b["section"], tuple(sorted(fix.items())), round(b["H"], 3))
        if key not in cache:
            cache[key] = _design_node(m[0], b, fix, S, None)
        des, _ = cache[key]
        ent.update(json.loads(json.dumps(des)))
        if ent.get("connection_id") is None:
            ent["connection_id"] = m[0].get("id")
        by_node[str(b["node"])] = ent
    dcs = [(n, ax, e["axes"][ax]["design_check"]["DC"]) for n, e in by_node.items() for ax in (e.get("axes") or {})
           if e["axes"][ax]["design_check"].get("DC") is not None]
    return {"schema": SCHEMA, "units": UNITS,
            "source": {"engine": "steltic", "rev": _engine_rev(), "rule": RULE},
            "classification": CLASSIFICATION,
            "stiffness_method": ("K_theta = MCE/0.005 rad (AISC 342-22 commentary Eq. C-C5-1, cited by commentary C5.2b "
                                 "for column bases; no design authority) unless the record supplies a tested or "
                                 "user-supplied value with its source (C5.2b: testing or analysis)"),
            "basis": ("AISC 341-22 D2.6 required strengths (D2.6a axial, D2.6b shear, D2.6c flexure); AISC 360-22 J8, "
                      "F11-1, J3.7 / Table J3.2, J3.8, J2.4 / Table J2.5 / Eq. J2-5; AISC 342-22 A5.2a material "
                      "properties, C5.2b, C5.3a.3, C5.3b.2, C5.4b.1, C5.4b.3, C5.5; stress-block equilibrium"),
            "note": "Built by base_connections.base_connection_block(pkg, cfg) from the agent's column-base records "
                    "(connections[i].geometry) and the analysis model; edit the records, never this block.",
            "by_node": by_node, "unassigned_bases": unassigned, "conflicts": conflicts,
            "max_DC": max((d for _, _, d in dcs), default=None)}


def _strip_source(blk):
    return {k: v for k, v in (blk or {}).items() if k != "source"}


def _declares_341_base(pkg):
    for c in pkg.get("connections") or []:
        if isinstance(c, dict) and str(c.get("id", "")).startswith("conn-base"):
            b = str(c.get("design_basis") or "")
            if "D2.6" in b and "does not apply" not in b:
                return True
    return False


def _cfg_fixed_bases(cfg):
    if not isinstance(cfg, dict):
        return False
    decl = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    bases = str(decl.get("bases", "")).lower()
    if bases:
        return ("fixed" in bases) or ("mixed" in bases) or ("custom" in bases)
    return str(cfg.get("base", "fixed")).lower() != "pinned"


def issues(pkg, cfg, bases=None):
    """Consistency findings for the export (list of strings)."""
    if not isinstance(pkg, dict):
        return []
    blk = pkg.get("base_connections")
    recs = records_with_geometry(pkg)
    if blk is None:
        if recs:
            return ["[base_connections] %d column-base record(s) carry 'geometry' but the calc_package has no "
                    "base_connections block -- run python -m steel_engine.base_connections <job root>" % len(recs)]
        return []
    if not isinstance(blk, dict) or blk.get("schema") != SCHEMA:
        return ["[base_connections] schema is not %s" % SCHEMA]
    if not isinstance(cfg, dict):
        return ["[base_connections] cfg.py could not be loaded, so the block cannot be verified"]
    try:
        ref = base_connection_block(pkg, cfg, bases=bases)
    except Exception as ex:
        return ["[base_connections] the helper failed (%s)" % ex]
    if ref is None:
        return ["[base_connections] block present but no column-base record carries 'geometry' -- the block must be "
                "built from the records"]
    out = []
    if json.dumps(_strip_source(ref), sort_keys=True) != json.dumps(_strip_source(blk), sort_keys=True):
        diff = [t for t in set(ref.get("by_node", {})) | set((blk.get("by_node") or {}))
                if json.dumps(ref["by_node"].get(t), sort_keys=True)
                != json.dumps((blk.get("by_node") or {}).get(t), sort_keys=True)]
        out.append("[base_connections] the block differs from the helper output (%d node(s) differ, e.g. %s) -- rebuild "
                   "it with python -m steel_engine.base_connections <job root>; never edit it"
                   % (len(diff), ", ".join(sorted(diff)[:5]) or "top-level keys"))
    if ref.get("unassigned_bases"):
        out.append("[base_connections] %d fixed column base(s) have no column-base record with geometry (e.g. %s) -- "
                   "design them (AISC 341-22 D2.6) and add 'geometry' to the record"
                   % (len(ref["unassigned_bases"]), "; ".join(ref["unassigned_bases"][:4])))
    if ref.get("conflicts"):
        out.append("[base_connections] %d base node(s) are admitted by more than one record (e.g. %s) -- narrow the "
                   "records with geometry node_tags" % (len(ref["conflicts"]), "; ".join(ref["conflicts"][:4])))
    seen = set()
    for n, e in ref["by_node"].items():
        st = e.get("status")
        cid = e.get("connection_id")
        if st == "incomplete_record" and cid not in seen:
            seen.add(cid)
            out.append("[connection %s] base geometry is missing designer inputs: %s (the engine supplies no defaults "
                       "for them)" % (cid, ", ".join(e.get("missing") or [])))
        elif st in ("unsupported_shape", "unknown_orientation") and (cid, st) not in seen:
            seen.add((cid, st))
            out.append("[base_connections] base node %s: %s -- %s" % (n, st, e.get("reason")))
        for ax, a in (e.get("axes") or {}).items():
            if any(not c.get("phiMn_kipin") for c in (a.get("design_check") or {}).get("cases") or []) \
                    and (cid, ax, "M0") not in seen:
                seen.add((cid, ax, "M0"))
                out.append("[connection %s] base flexure about the %s axis: no design strength at one of the Pu cases "
                           "(the uplift exceeds the tension components)" % (cid, ax))
            dc = (a.get("design_check") or {}).get("DC")
            if dc is not None and dc > 1.0 and (cid, ax, "M") not in seen:
                seen.add((cid, ax, "M"))
                out.append("[connection %s] base flexure about the %s axis: D/C %.2f > 1.0 (Mu %.0f kip-in, %s)"
                           % (cid, ax, dc, a["design_check"]["Mu_kipin"], a["design_check"]["Mu_basis"]))
        for ax, s in (e.get("shear_check") or {}).items():
            if s.get("DC") is not None and s["DC"] > 1.0 and (cid, ax, "V") not in seen:
                seen.add((cid, ax, "V"))
                out.append("[connection %s] base shear along the %s-axis bending direction: D/C %.2f > 1.0 (Vu %.1f kip, %s)"
                           % (cid, ax, s["DC"], s["Vu_kip"], s["Vu_basis"]))
        for c in e.get("components") or []:
            dcm = (c.get("design_check") or {})
            for ax, r in dcm.items():
                if r.get("DC") is not None and r["DC"] > 1.0 and (cid, ax, "J3.8") not in seen:
                    seen.add((cid, ax, "J3.8"))
                    out.append("[connection %s] anchor rods, combined tension and shear (AISC 360-22 J3.8) with the "
                               "%s-axis demands: D/C %.2f > 1.0" % (cid, ax, r["DC"]))
    return out


def missing_export_issue(pkg, cfg):
    """A seismic (AISC 341) design with rotationally fixed bases declared in the cfg, a column-base slot, and neither
    base records with geometry nor the block: the D2.6 base design export is missing."""
    if not isinstance(pkg, dict) or pkg.get("base_connections") is not None or records_with_geometry(pkg):
        return []
    if _declares_341_base(pkg) and _cfg_fixed_bases(cfg):
        return ["[base_connections] the model has fixed column bases and the design uses AISC 341-22 D2.6, but no "
                "column-base record carries 'geometry' -- design the base connections (exposed base plate, anchor rods, "
                "welds) and export them with python -m steel_engine.base_connections <job root> (contract/AGENT_START.md, "
                "column bases)"]
    return []


def write_block(root, name=None):
    """Load <root>/cfg.py and <root>/design/calc_package.json, build the block and write it into the package.
    Returns the block (None when no base record carries geometry; an existing block is then removed). The BIM export
    carries the block unchanged into design/bim_package.json as design_context['base_connections'] (every non-list
    calc_package entry goes there), so the BIM package is never edited here."""
    path = os.path.join(root, "design", "calc_package.json")
    pkg = json.load(open(path, encoding="utf-8"))
    import types
    src = open(os.path.join(root, "cfg.py"), encoding="utf-8").read()
    _engine()
    m = types.ModuleType("cfg_base_conn"); m.__file__ = os.path.join(root, "cfg.py")
    exec(compile(src, m.__file__, "exec"), m.__dict__)
    blk = base_connection_block(pkg, m.cfg)
    if blk is None:
        pkg.pop("base_connections", None)
    else:
        pkg["base_connections"] = blk
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pkg, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return blk


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python -m steel_engine.base_connections <job root>")
        return 2
    blk = write_block(argv[0])
    if blk is None:
        print("[base_connections] no column-base record carries 'geometry': no block written")
        return 0
    st = {}
    for e in blk["by_node"].values():
        st[e.get("status")] = st.get(e.get("status"), 0) + 1
    print("[base_connections] %d base node(s) %s; unassigned %d, conflicts %d, max D/C %s"
          % (len(blk["by_node"]), st, len(blk["unassigned_bases"]), len(blk["conflicts"]), blk.get("max_DC")))
    bad = blk["unassigned_bases"] or blk["conflicts"] or (blk.get("max_DC") or 0) > 1.0 or any(
        e.get("status") in ("incomplete_record", "unsupported_shape", "unknown_orientation") for e in blk["by_node"].values())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
