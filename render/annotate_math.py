"""Solver-math annotations for the LinkedIn cut: show the equations and the iterations
that produced the frames instead of story callouts.

  * opener   the headline (as in render/annotate.py)
  * setup    what the engine sums for every particle (softened Newtonian gravity), under a
             context line saying how often it is recalculated; both appear at once
  * process  the kick-drift-kick update the integrator repeats every step
  * always   the energy error |E(t) - E(0)| / |E(0)| of the frame's own step, read from the
             run's energy.csv, next to the clock; it locks when the run ends
  * result   result phrase; end card with the repository link (end_3, if given)

Every number comes from the run itself (energy.csv, logged by nbody/run.py at every step).
"""
import csv
from pathlib import Path

import numpy as np

from render.annotate import ease, env, font, layout_words, text_op

EQUATION = "aᵢ = G Σⱼ mⱼ (rⱼ − rᵢ) / (|rⱼ − rᵢ|² + ε²)^{3/2}"


def read_energy_log(run_dir):
    with open(Path(run_dir) / "energy.csv") as fh:
        rows = list(csv.DictReader(fh))
    step = np.array([int(r["step"]) for r in rows])
    assert np.all(step == np.arange(len(step))), "energy.csv must list every step once"
    E = np.array([float(r["energy"]) for r in rows])
    out = {"E": E, "dE": np.abs(E - E[0]) / abs(E[0]), "n_steps": int(step[-1])}
    if "interactions" in rows[0]:            # force terms per step (runs made since commit 1137a5f)
        out["inter"] = np.array([int(r["interactions"]) for r in rows], dtype=np.int64)
        out["cum"] = np.cumsum(out["inter"])
    return out


def fmt_readout(log, k):
    return (f"energy error {100 * log['dE'][k]:.3f}%",)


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
    safe = (M, W - M, M, clock_base - CS - 56)
    seg = [f["segment"] for f in frames]
    first = lambda s: seg.index(s)
    last = lambda s: len(seg) - 1 - seg[::-1].index(s)
    T = cfg["text"]
    vals = metrics["_vals"]
    log = read_energy_log(run_dir)
    n_part = int(metrics["n_particles"])
    sim = params["simulation"]
    theta, leaf, eps = float(sim["theta"]), int(sim["leaf_size"]), float(sim["softening_kpc"])

    ops = [[] for _ in frames]
    live = [{} for _ in frames]
    beats = []

    # ---- opener headline (as in annotate.py) ---------------------------------------------
    o0, o1 = first("opener"), last("opener")
    _, wh, hh = layout_words(T["headline"], HS)
    for i in range(o0, o1 + 1):
        ops[i].append(text_op(T["headline"], HS, (M, M, M + wh, M + hh), i, o0 - 1, o1 + 1, "headline",
                              mode="settle"))

    # ---- B1: the equation, under a line saying how often it is recalculated -------------
    s0 = first("setup")
    q_end = int(round(float(A.get("equation_until_s", 5.5)) * fps))
    _, wq, hq = layout_words(EQUATION, QS, "center")
    dt = float(sim["dt_myr"])
    ctx = T["equation_context"].format(every="million years" if dt == 1 else f"{dt:g} million years")
    XS = int(A.get("context_px", 38))
    _, wc, hc = layout_words(ctx, XS, "center")
    bc = np.array([(W - wc) / 2, M + 4, (W + wc) / 2, M + 4 + hc])
    bq = np.array([(W - wq) / 2, bc[3] + 16, (W + wq) / 2, bc[3] + 16 + hq])
    q0 = s0 + int(A.get("equation_delay_frames", 2))
    for i in range(s0, q_end):                 # whole lines fade in together (no typing)
        ops[i].append(text_op(ctx, XS, bc, i, q0, q_end, "label", align="center", stagger=0))
        ops[i].append(text_op(EQUATION, QS, bq, i, q0, q_end, "equation", align="center", stagger=0))
    beats.append({"what": "equation", "text": ctx + " | " + EQUATION, "start": q0, "end": q_end})

    nuc_px = np.array(frames_nuclei(frames, cams, metrics))

    # ---- B2: the update repeated every step --------------------------------------------
    b2s = q_end + 6
    b2e = b2s + int(round(float(A.get("update_s", 4.6)) * fps))
    upd = T["update"].format(dt=float(params["simulation"]["dt_myr"]))
    _, wu, hu = layout_words(upd, LS)
    bu = np.array([M, M + 4, M + wu, M + 4 + hu])
    for i in range(b2s, b2e):
        ops[i].append(text_op(upd, LS, bu, i, b2s, b2e, "label", stagger=1))
    beats.append({"what": "update", "text": upd, "start": b2s, "end": b2e})

    # ---- readout (bottom right), locks when the run ends -------------------------------
    r0, e0, e1 = first("result"), first("endcard"), last("endcard")
    p0 = first("process")
    for i in range(p0, e1 + 1):
        k = frames[i]["step"]
        lines = fmt_readout(log, k)              # energy error (on the clock's row)
        live[i]["readout"] = " | ".join(lines)
        for txt, base in zip(lines, row[2:]):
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
    es = int(A.get("endcard_stagger", 2))
    link = T.get("end_3")
    KS = int(A.get("link_px", OS))
    if link:
        _, wk, hk = layout_words(link, KS, "center")
    for i in range(e0, e1 + 1):
        bt = np.array([(W - wt) / 2, M + 30, (W + wt) / 2, M + 30 + ht])
        bs2 = np.array([(W - ws) / 2, M + 30 + ht + 26, (W + ws) / 2, M + 56 + ht + hs])
        ops[i].append(text_op(T["end_1"].format(**vals), RS, bt, i, e0 + 1, e1 + 8, "title", align="center",
                              stagger=es))
        ops[i].append(text_op(T["end_2"].format(**vals), LS, bs2, i, e0 + 3, e1 + 8, "label", align="center",
                              stagger=es))
        if link:                               # repository link under the Python line
            bk = np.array([(W - wk) / 2, bs2[3] + 22, (W + wk) / 2, bs2[3] + 22 + hk])
            ops[i].append(text_op(link, KS, bk, i, e0 + 5, e1 + 8, "link", align="center", stagger=es))
    if link:
        beats.append({"what": "link", "text": link, "start": e0 + 5, "end": e1})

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
    sheet = [0, (first("opener") + last("opener")) // 2, q0 + 12, p0 + 40, b2s + 40, b2e + 60, r0 + 60, e1]
    return live, {"beats": beats, "sheet_frames": sheet,
                  "solver": {"energy_log": str(Path(run_dir) / "energy.csv"), "n_particles": n_part,
                             "n_steps": log["n_steps"],
                             "final_energy_error": float(log["dE"][-1]),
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
