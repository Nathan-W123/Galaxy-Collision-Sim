"""Solver-math annotations for the LinkedIn cut: show the equations and the iterations
that produced the frames instead of story callouts.

  * opener   the headline (as in render/annotate.py)
  * setup    the equation the engine sums for every particle (softened Newtonian gravity)
             and the force web of one star: a line from the star to every term of its
             Barnes-Hut sum, as recorded by the tree walk on that frame's snapshot, with a
             live count of its terms
  * process  the kick-drift-kick update the integrator repeats every step, then the number
             of force terms the tree summed in the frame's step against the all-pairs count
  * always   a readout (total force terms so far, step, energy error) read from the run's
             energy.csv for the frame's own step; it locks when the run ends
  * result   result phrase; end card as before

Every number comes from the run itself: energy.csv (logged by nbody/run.py at every step:
energy and the force terms summed by the tree) or the tree walk of the shown snapshot.
"""
import csv
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d

from nbody.io import read_snapshot
from nbody.tree import Octree
from nbody.units import G as G_UNITS
from render.annotate import (box_at, clamp_box, ease, ensure_clear, env, font, layout_words, leader,
                             place, text_op)

EQUATION = "aᵢ = G Σⱼ mⱼ (rⱼ − rᵢ) / (|rⱼ − rᵢ|² + ε²)³⁄²"


def read_energy_log(run_dir):
    with open(Path(run_dir) / "energy.csv") as fh:
        rows = list(csv.DictReader(fh))
    if "interactions" not in rows[0]:
        raise SystemExit(f"{run_dir}/energy.csv has no interactions column: re-run the simulation "
                         "with the current engine (nbody/run.py logs force terms per step)")
    step = np.array([int(r["step"]) for r in rows])
    assert np.all(step == np.arange(len(step))), "energy.csv must list every step once"
    E = np.array([float(r["energy"]) for r in rows])
    inter = np.array([int(r["interactions"]) for r in rows], dtype=np.int64)
    return {"E": E, "dE": np.abs(E - E[0]) / abs(E[0]), "inter": inter, "cum": np.cumsum(inter),
            "n_steps": int(step[-1])}


def fmt_readout(log, k):
    return (f"{int(log['cum'][k]):,} force terms",
            f"step {k:,} / {log['n_steps']:,}",
            f"energy error {100 * log['dE'][k]:.3f}%")


def choose_probe(pos, mass, galaxy, ptype, r_lo=8.0, r_hi=12.0):
    """A disk star of galaxy 0, 8-12 kpc from its centre, on the side facing galaxy 1."""
    ca = np.average(pos[galaxy == 0], 0, mass[galaxy == 0])
    cb = np.average(pos[galaxy == 1], 0, mass[galaxy == 1])
    u = (cb - ca) / np.linalg.norm(cb - ca)
    cand = np.nonzero((galaxy == 0) & (ptype == 0))[0]
    rel = pos[cand] - ca
    r = np.linalg.norm(rel, axis=1)
    ok = (r > r_lo) & (r < r_hi)
    cosang = (rel[ok] @ u) / r[ok]
    return int(cand[ok][np.argmax(cosang)])


def probe_terms(pos, mass, probe, theta, leaf, eps, G):
    """Every term of the probe's force sum: (positions, masses) of accepted cells (their
    centre of mass) and of the single particles in opened leaves."""
    t = Octree(pos, mass, theta, leaf, True)
    status, _, _ = t.walk_record(probe, eps, G)
    nt = t.node_table()
    acc_nodes = np.nonzero(status == 1)[0]
    leaves = np.nonzero(status == 2)[0]
    parts = np.concatenate([t.order[nt["start"][l]:nt["end"][l]] for l in leaves]) if len(leaves) else \
        np.zeros(0, np.int64)
    parts = parts[parts != probe]
    tp = np.concatenate([nt["com"][acc_nodes], pos[parts]])
    tm = np.concatenate([nt["mass"][acc_nodes], mass[parts]])
    return tp, tm


def project_segments(cam, p3, q3, near):
    """Project 3D segments p3 -> q3[k], clipping each at camera depth `near`."""
    _, _, zp = cam.project(p3[None])
    _, _, zq = cam.project(q3)
    zp = float(zp[0])
    q = q3.copy()
    behind = zq < near
    if np.any(behind):
        t = (zp - near) / (zp - zq[behind])
        q[behind] = p3 + t[:, None] * (q3[behind] - p3)
    qx, qy, _ = cam.project(q)
    return np.stack([qx, qy], 1)


def build(frames, cams, metrics, callouts, cfg, W, H, run_dir, params):
    A = cfg.get("annotations", {})
    M = int(A.get("margin", 64))
    HS = int(A.get("headline_px", 66))
    RS = int(A.get("result_px", 58))
    LS = int(A.get("label_px", 44))
    QS = int(A.get("equation_px", 50))
    OS = int(A.get("readout_px", 38))
    CS = int(A.get("clock_px", 48))
    fps = int(cfg.get("fps", 30))
    bar_y = H - M - 6
    clock_base = bar_y - 22
    row = [clock_base - 2 * (OS + 8), clock_base - (OS + 8), clock_base]   # readout baselines
    safe = (M, W - M, M, row[0] - OS - 24)
    seg = [f["segment"] for f in frames]
    first = lambda s: seg.index(s)
    last = lambda s: len(seg) - 1 - seg[::-1].index(s)
    T = cfg["text"]
    vals = metrics["_vals"]
    log = read_energy_log(run_dir)
    n_part = int(metrics["n_particles"])
    sim = params["simulation"]
    theta, leaf, eps = float(sim["theta"]), int(sim["leaf_size"]), float(sim["softening_kpc"])
    G = G_UNITS

    ops = [[] for _ in frames]
    live = [{} for _ in frames]
    beats = []

    # ---- opener headline (as in annotate.py) ---------------------------------------------
    o0, o1 = first("opener"), last("opener")
    _, wh, hh = layout_words(T["headline"], HS)
    for i in range(o0, o1 + 1):
        ops[i].append(text_op(T["headline"], HS, (M, M, M + wh, M + hh), i, o0 - 1, o1 + 1, "headline",
                              mode="settle"))

    # ---- B1: the equation + one star's force web ------------------------------------------
    s0 = first("setup")
    q_end = int(round(float(A.get("equation_until_s", 5.5)) * fps))
    _, wq, hq = layout_words(EQUATION, QS, "center")
    sub = T["equation_sub"].format(n_particles=n_part, n_steps=log["n_steps"])
    _, ws_, hs_ = layout_words(sub, OS + 2, "center")
    bq = np.array([(W - wq) / 2, M + 4, (W + wq) / 2, M + 4 + hq])
    bs = np.array([(W - ws_) / 2, bq[3] + 14, (W + ws_) / 2, bq[3] + 14 + hs_])
    for i in range(s0, q_end):
        ops[i].append(text_op(EQUATION, QS, bq, i, s0 + 2, q_end, "equation", align="center", stagger=2))
        ops[i].append(text_op(sub, OS + 2, bs, i, s0 + 22, q_end, "label", align="center", stagger=2))
    beats.append({"what": "equation", "text": EQUATION + " | " + sub, "start": s0 + 2, "end": q_end})

    w0 = s0 + int(round(float(A.get("web_from_s", 0.5)) * fps))
    w1 = q_end
    st = np.load(Path(run_dir) / "static.npz")
    mass, galaxy, ptype = st["mass"], st["galaxy"], st["ptype"]
    pos0 = read_snapshot(Path(run_dir) / "snapshots" / f"snap_{frames[w0]['step']:07d}.npz")["pos"].astype(np.float64)
    probe = choose_probe(pos0, mass, galaxy, ptype)
    web, ppx, nterms = [], [], []
    for i in range(w0, w1):
        pos = read_snapshot(Path(run_dir) / "snapshots" / f"snap_{frames[i]['step']:07d}.npz")["pos"].astype(np.float64)
        tp, tm = probe_terms(pos, mass, probe, theta, leaf, eps, G)
        f = tm / (np.sum((tp - pos[probe]) ** 2, axis=1) + eps * eps)   # size of each term's pull
        near = 0.05 * float(frames[i].get("dist", 150.0))
        seg2 = project_segments(cams[i], pos[probe], tp, near)
        px, py, _ = cams[i].project(pos[probe][None])
        web.append((seg2, np.log10(f)))
        ppx.append([px[0], py[0]])
        nterms.append(len(tm))
    lo, hi = np.percentile(web[0][1], 40), np.percentile(web[0][1], 99.7)   # fixed brightness scale
    ppx = np.array(ppx)
    lab_lines = T["probe"].format(n=nterms[0], n_all=n_part - 1)
    _, wl, hl = layout_words(lab_lines, LS)
    nuc_px = np.array(frames_nuclei(frames, cams, metrics))
    rng = list(range(w0, w1))
    sm = gaussian_filter1d(ppx, 2.0, axis=0, mode="nearest")
    ang, dist, _ = place(sm, nuc_px[rng], wl, hl, safe, prefer=("down-right", "down-left", "right", "left"),
                         dists=(60, 100, 150))
    for j, i in enumerate(rng):
        a = env(i, w0, w1, 8)
        seg2, lf = web[j]
        al = np.clip((lf - lo) / (hi - lo), 0, 1) ** 1.3
        keep = al > 0.02
        ops[i].append({"type": "web", "p0": ppx[j].tolist(), "pts": seg2[keep].tolist(),
                       "alpha": (a * (0.12 + 0.83 * al[keep])).tolist()})
        ops[i].append({"type": "dot", "c": ppx[j].tolist(), "r": 6, "alpha": a})
        ops[i].append({"type": "ring", "c": ppx[j].tolist(), "r": 16, "alpha": 0.7 * a, "width": 2})
        txt = T["probe"].format(n=nterms[j], n_all=n_part - 1)
        live[i]["probe_terms"] = txt
        b = ensure_clear(clamp_box(box_at(sm[j], ang, dist, wl, hl), safe), nuc_px[i], safe)
        ops[i].append(text_op(txt, LS, b, i, w0 + 6, w1, "label", mode="static", tnum=True))
        ln = leader(ppx[j], b, gap=22)
        if ln:
            ops[i].append({"type": "line", "pts": ln, "alpha": 0.5 * env(i, w0 + 6, w1), "width": 2})
    beats.append({"what": "force web", "probe": probe, "start": w0, "end": w1,
                  "terms": [int(nterms[0]), int(min(nterms)), int(max(nterms))]})

    # ---- B2: the update repeated every step --------------------------------------------
    b2s = q_end + 6
    b2e = b2s + int(round(float(A.get("update_s", 4.6)) * fps))
    upd = T["update"].format(dt=float(params["simulation"]["dt_myr"]))
    _, wu, hu = layout_words(upd, LS)
    bu = np.array([M, M + 4, M + wu, M + 4 + hu])
    for i in range(b2s, b2e):
        ops[i].append(text_op(upd, LS, bu, i, b2s, b2e, "label", stagger=1))
    beats.append({"what": "update", "text": upd, "start": b2s, "end": b2e})

    # ---- B3: terms this step vs all pairs ----------------------------------------------
    b3s = b2e + 6
    b3e = first("result") - 4
    pairs = n_part * (n_part - 1)
    for i in range(b3s, b3e):
        k = frames[i]["step"]
        txt = T["terms_step"].format(n=int(log["inter"][k]))
        live[i]["terms_step"] = txt
        _, wt_, ht_ = layout_words(txt, LS, tnum=True)
        ops[i].append(text_op(txt, LS, (M, M + 4, M + wt_, M + 4 + ht_), i, b3s, b3e, "label", mode="static",
                              tnum=True))
        tp_ = T["pairs"].format(n=pairs)
        _, wp_, hp_ = layout_words(tp_, LS)
        y2 = M + 4 + ht_ + 10
        ops[i].append(text_op(tp_, LS, (M, y2, M + wp_, y2 + hp_), i, b3s + 8, b3e, "label", stagger=2))
    beats.append({"what": "terms per step", "start": b3s, "end": b3e, "pairs": pairs})

    # ---- readout (bottom right), locks when the run ends -------------------------------
    r0, e0, e1 = first("result"), first("endcard"), last("endcard")
    p0 = first("process")
    for i in range(p0, e1 + 1):
        k = frames[i]["step"]
        lines = fmt_readout(log, k)
        live[i]["readout"] = " | ".join(lines)
        for txt, base in zip(lines, row):
            _, wt_, ht_ = layout_words(txt, OS, tnum=True)
            asc = font(OS).getmetrics()[0]
            box = (W - M - wt_, base - asc, W - M, base - asc + ht_)
            op = text_op(txt, OS, box, i, p0, e1 + 8, "readout", mode="static", tnum=True,
                         pulse_at=r0 if i >= r0 else None)
            ops[i].append(op)
    beats.append({"what": "readout", "start": p0, "lock": r0})

    # ---- result phrase + end card ------------------------------------------------------
    phr = T["result_1"].format(**vals)
    _, w1_, h1_ = layout_words(phr, RS)
    b1 = np.array([M, M + 10, M + w1_, M + 10 + h1_])
    for i in range(r0, e0):
        ops[i].append(text_op(phr, RS, b1, i, r0 + 4, e0, "title", stagger=3))
    t1, wt, ht = layout_words(T["end_1"].format(**vals), RS, "center")
    t2_, ws, hs = layout_words(T["end_2"].format(**vals), LS, "center")
    for i in range(e0, e1 + 1):
        bt = np.array([(W - wt) / 2, M + 30, (W + wt) / 2, M + 30 + ht])
        bs2 = np.array([(W - ws) / 2, M + 30 + ht + 26, (W + ws) / 2, M + 56 + ht + hs])
        ops[i].append(text_op(T["end_1"].format(**vals), RS, bt, i, e0 + 1, e1 + 8, "title", align="center",
                              stagger=2))
        ops[i].append(text_op(T["end_2"].format(**vals), LS, bs2, i, e0 + 5, e1 + 8, "label", align="center",
                              stagger=2))

    # ---- clock + progress bar (no event ticks: there are no event callouts) -------------
    t_end = metrics["t_end_gyr"]
    for i, f in enumerate(frames):
        if f["segment"] == "opener":
            continue
        a = ease((i - first("setup") + 1) / 6) if f["segment"] == "setup" else 1.0
        ops[i].append({"type": "clock", "text": T["clock"].format(t=f["time_gyr"]), "size": CS, "x": M,
                       "base": clock_base, "alpha": a})
        ops[i].append({"type": "timeline", "x0": M, "x1": W - M, "y": bar_y, "h": 6, "p": f["time_gyr"] / t_end,
                       "ticks": [], "alpha": a})
    for i, f in enumerate(frames):
        for o in ops[i]:
            if o["type"] == "text":
                o["safe"] = [M, W - M, M, H - M]
        f["ops"] = ops[i]
        f["nuclei_px"] = nuc_px[i].tolist()
    sheet = [0, w0 + 30, p0 + 30, b2s + 40, b3s + 40, r0 + 60, e0 + 40]
    return live, {"beats": beats, "probe": probe, "sheet_frames": sheet,
                  "solver": {"energy_log": str(Path(run_dir) / "energy.csv"), "n_particles": n_part,
                             "n_steps": log["n_steps"], "pairs_per_step": pairs,
                             "total_terms": int(log["cum"][-1]), "final_energy_error": float(log["dE"][-1]),
                             "theta": theta, "leaf_size": leaf, "softening_kpc": eps}}


def frames_nuclei(frames, cams, metrics):
    ser = metrics["series"]
    idx = {int(s): k for k, s in enumerate(ser["step"])}
    na, nb = np.array(ser["nucleus_a"]), np.array(ser["nucleus_b"])
    out = []
    for f, c in zip(frames, cams):
        k = idx[f["step"]]
        px, py, _ = c.project(np.array([na[k], nb[k]]))
        out.append([[px[0], py[0]], [px[1], py[1]]])
    return out
