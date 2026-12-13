"""Measure every number shown in the LinkedIn cut directly from the snapshots.

    python -m render.cut_metrics output/runs/linkedin_collision_72k [--out metrics.json]

Definitions (all distances in kpc, times in Gyr, measured on every saved snapshot):
  nucleus      shrinking-sphere centre of a galaxy's bulge star particles
  separation   distance between the two nuclei
  first pass   first local minimum of the separation (snapshot cadence 1 Myr)
  nuclei merge earliest snapshot after which the separation stays below 1 kpc
               (0.5 and 2 kpc thresholds reported for robustness)
  tails        tail reach reported where the tails are longest while the two nuclei are
               still >= 40 kpc apart (between the first and second passage)
  tail reach   for each galaxy, the 99th-percentile distance from its own nucleus of
               its star particles (disk + bulge) that are still closer to their own
               nucleus than to the other galaxy's (so stars pulled into the bridge or
               captured by the companion do not count); reported at the first apocentre
               (largest separation between the first and second passage)
  flung out    fraction of all star particles farther than 30 kpc from the remnant
               nucleus (shrinking-sphere centre of all bulge stars) at the last snapshot
  remnant      axis ratios (iterative inertia tensor) and V/sigma of stars within 10 kpc
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from nbody.analysis import shrinking_sphere_center  # noqa: E402
from nbody.io import (PTYPE_BULGE, PTYPE_DISK, read_checkpoint, read_json,  # noqa: E402
                      read_snapshot, read_static)

_ST = None


def _init(run_dir):
    global _ST
    _ST = read_static(Path(run_dir) / "static.npz")


def _measure(path):
    st = _ST
    s = read_snapshot(path)
    pos = s["pos"].astype(np.float64)
    gal, pt = st["galaxy"], st["ptype"]
    stars = np.isin(pt, [PTYPE_DISK, PTYPE_BULGE])
    nuc = []
    for g in (0, 1):
        b = pos[(gal == g) & (pt == PTYPE_BULGE)]
        nuc.append(shrinking_sphere_center(b, n_min=200))
    reach, tipdir = [], []
    for g in (0, 1):
        c, other = nuc[g], nuc[1 - g]
        d = pos[(gal == g) & stars] - c
        r = np.linalg.norm(d, axis=1)
        # tail stars: exclude stars pulled over to the companion (bridge / captured stars),
        # i.e. keep stars still closer to their own nucleus than to the other one
        own = r <= np.linalg.norm(pos[(gal == g) & stars] - other, axis=1)
        if np.linalg.norm(other - c) < 5.0:          # nuclei merged: no companion to exclude
            own[:] = True
        p99 = float(np.percentile(r[own], 99))
        reach.append(p99)
        tipdir.append(tail_direction(d[own & (r > p99)]).tolist())
    return (int(s["step"]), float(s["time_gyr"]), nuc[0].tolist(), nuc[1].tolist(), reach, tipdir)


def tail_direction(d):
    """Direction of the outermost stars (used only to lay the on-screen ruler along the
    tail).  If they form one group, its mean direction; if they split (e.g. tail and
    bridge), the mean direction of the larger group along the principal axis."""
    u = d / np.linalg.norm(d, axis=1)[:, None]
    m = u.mean(axis=0)
    if np.linalg.norm(m) > 0.5:
        return m / np.linalg.norm(m)
    w, v = np.linalg.eigh(np.cov(u.T))
    e = v[:, -1]
    side = u @ e > 0
    grp = u[side] if side.sum() >= (~side).sum() else u[~side]
    m = grp.mean(axis=0)
    return m / np.linalg.norm(m)


def remnant_shape(pos, vel, mass, centre, rmax=10.0):
    x = pos - centre
    r = np.linalg.norm(x, axis=1)
    sel = r < rmax
    x, v, m = x[sel], vel[sel], mass[sel]
    v = v - (m[:, None] * v).sum(0) / m.sum()
    # iterative reduced inertia tensor (ellipsoidal shell), Allgood et al. style
    q = s = 1.0
    axes = np.eye(3)
    for _ in range(50):
        xe = x @ axes
        rr2 = xe[:, 0] ** 2 + (xe[:, 1] / q) ** 2 + (xe[:, 2] / s) ** 2
        w = m / np.maximum(rr2, 1e-6)
        I = np.einsum("i,ij,ik->jk", w, x, x)
        ev, evec = np.linalg.eigh(I)
        order = np.argsort(ev)[::-1]
        ev, evec = ev[order], evec[:, order]
        q_new, s_new = np.sqrt(ev[1] / ev[0]), np.sqrt(ev[2] / ev[0])
        axes = evec
        if abs(q_new - q) < 1e-4 and abs(s_new - s) < 1e-4:
            q, s = q_new, s_new
            break
        q, s = q_new, s_new
    L = (m[:, None] * np.cross(x, v)).sum(0)
    zhat = L / np.linalg.norm(L)
    R = x - (x @ zhat)[:, None] * zhat
    Rn = np.linalg.norm(R, axis=1)
    ok = Rn > 0.1
    ephi = np.cross(zhat, R[ok] / Rn[ok, None])
    vphi = np.einsum("ij,ij->i", v[ok], ephi)
    V = float(np.average(vphi, weights=m[ok]))
    sigma = float(np.sqrt(np.average(np.sum(v ** 2, axis=1), weights=m) / 3.0))
    return {"b_over_a": float(q), "c_over_a": float(s), "V_rot_kms": V, "sigma_1d_kms": sigma,
            "V_over_sigma": V / sigma, "n_stars": int(sel.sum())}


def measure(run_dir, workers=4):
    run_dir = Path(run_dir)
    meta = read_json(run_dir / "run_meta.json")
    st = read_static(run_dir / "static.npz")
    files = sorted((run_dir / "snapshots").glob("snap_*.npz"))
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(str(run_dir),)) as ex:
        rows = list(ex.map(_measure, files, chunksize=16))
    step = np.array([r[0] for r in rows])
    t = np.array([r[1] for r in rows])
    n0 = np.array([r[2] for r in rows])
    n1 = np.array([r[3] for r in rows])
    reach = np.array([r[4] for r in rows])
    tipdir = np.array([r[5] for r in rows])
    sep = np.linalg.norm(n1 - n0, axis=1)

    # first pass: first local minimum of the separation
    i = int(np.argmax((sep[1:-1] < sep[:-2]) & (sep[1:-1] <= sep[2:]))) + 1
    first = {"time_gyr": float(t[i]), "step": int(step[i]), "separation_kpc": float(sep[i])}
    # second pass: next local minimum after the first apocentre
    after = np.arange(i + 1, sep.size - 1)
    mins = [k for k in after if sep[k] < sep[k - 1] and sep[k] <= sep[k + 1] and sep[k] < 0.7 * sep[i:k].max()]
    second = {"time_gyr": float(t[mins[0]]), "separation_kpc": float(sep[mins[0]])} if mins else None
    k_apo = i + int(np.argmax(sep[i:mins[0]])) if mins else int(np.argmax(sep[i:]))
    # tails at their longest while the galaxies are still clearly apart (>= 40 kpc) before
    # they fall back together for the second passage
    k2 = mins[0] if mins else sep.size - 1
    cand = [k for k in range(i + 1, k2) if sep[k] >= 40.0]
    k_long = max(cand, key=lambda k: reach[k].max())
    longest = {"time_gyr": float(t[k_long]), "step": int(step[k_long]), "separation_kpc": float(sep[k_long]),
               "tail_reach_kpc_per_galaxy": [float(x) for x in reach[k_long]],
               "tail_reach_kpc": float(reach[k_long].max()), "min_separation_kpc": 40.0}
    apo = {"time_gyr": float(t[k_apo]), "step": int(step[k_apo]), "separation_kpc": float(sep[k_apo]),
           "tail_reach_kpc_per_galaxy": [float(x) for x in reach[k_apo]],
           "tail_reach_kpc": float(reach[k_apo].max())}

    def merged_at(thr):
        above = np.nonzero(sep >= thr)[0]
        if above.size == 0:
            return float(t[0])
        k = above[-1] + 1
        return float(t[k]) if k < t.size else None

    merge = {f"{thr:g}_kpc": merged_at(thr) for thr in (0.5, 1.0, 2.0)}

    # final snapshot: flung-out fraction and remnant shape (needs velocities -> checkpoint)
    last = read_snapshot(files[-1])
    pos = last["pos"].astype(np.float64)
    stars = np.isin(st["ptype"], [PTYPE_DISK, PTYPE_BULGE])
    bulge = st["ptype"] == PTYPE_BULGE
    centre = shrinking_sphere_center(pos[bulge], n_min=200)
    rs = np.linalg.norm(pos[stars] - centre, axis=1)
    flung = {"time_gyr": float(last["time_gyr"]), "radius_kpc": 30.0,
             "fraction": float(np.mean(rs > 30.0)), "count": int(np.sum(rs > 30.0)),
             "n_stars": int(stars.sum()), "fraction_beyond_50kpc": float(np.mean(rs > 50.0))}
    ck = sorted((run_dir / "checkpoints").glob("ckpt_*.npz"))[-1]
    c = read_checkpoint(ck)
    shape = None
    if int(c["step"]) == int(last["step"]):
        shape = remnant_shape(c["pos"][stars], c["vel"][stars], st["mass"][stars], centre)
        shape["time_gyr"] = float(last["time_gyr"])
    return {
        "run": str(run_dir.relative_to(REPO)) if run_dir.is_absolute() else str(run_dir),
        "git_commit": meta["git_commit"], "param_sha256": meta["param_sha256"],
        "n_particles": meta["n_particles"], "n_stars": int(stars.sum()),
        "n_disk": int((st["ptype"] == PTYPE_DISK).sum()), "n_bulge": int(bulge.sum()),
        "n_dark_matter": int((st["ptype"] == 0).sum()),
        "snapshot_cadence_myr": float(np.median(np.diff(t)) * 1e3),
        "t_end_gyr": float(t[-1]),
        "first_pass": first, "first_apocentre": apo, "tails_longest": longest, "second_pass": second,
        "nuclei_merge_gyr": merge, "flung_out": flung, "remnant": shape,
        "series": {"step": step.tolist(), "time_gyr": t.tolist(), "separation_kpc": sep.tolist(),
                   "tail_reach_kpc": reach.max(axis=1).tolist(),
                   "nucleus_a": n0.tolist(), "nucleus_b": n1.tolist(),
                   "tail_reach_a": reach[:, 0].tolist(), "tail_reach_b": reach[:, 1].tolist(),
                   "tail_dir_a": tipdir[:, 0].tolist(), "tail_dir_b": tipdir[:, 1].tolist()},
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    m = measure(a.run_dir)
    out = Path(a.out) if a.out else Path(a.run_dir) / "cut_metrics.json"
    out.write_text(json.dumps(m, indent=1))
    show = {k: v for k, v in m.items() if k != "series"}
    print(json.dumps(show, indent=1))


if __name__ == "__main__":
    main()
