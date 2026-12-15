# Project lessons (galaxy-collision explainer)
### P-01 · The MW/M31 disk models are bar-unstable; thickening is mostly physics
- Observation: ELK X = 0.74 (MW) and 0.79 (M31) for the vdM2012 III models; bars (A2 up to 0.3) form within ~1 Gyr and thicken the inner disks at any N.
- Evidence: 2026-11-13 heating test (output/logs/heating_report.md)
- Adjustment: do not chase disk thickness with particle count; handle crispness in the renderer and framing.
- Scope: project
- Status: provisional
- Outcomes:
### P-02 · dt = 2 Myr is too coarse at 0.15-0.2 kpc softening
- Observation: isolated disk drifted 0.8-1.1 % energy in 2 Gyr at dt = 2 Myr (vs 0.07 % at 1 Myr).
- Evidence: 2026-11-13 heating runs c, d
- Adjustment: keep dt = 1 Myr for production; 100k x 10 Gyr = ~80 min on 4 cores.
- Scope: project
- Status: validated (MW-M31 production run: 0.53 % over 10 Gyr at dt = 1 Myr)
- Outcomes: +2026-11-13
### P-03 · Annotations anchored to a derived metric must freeze it once it locks
- Observation: the tail ruler and its label followed the per-snapshot tail direction; when the nuclei came within 5 kpc of each other, the own-star split broke down and the direction flipped, so the locked label flew 190 px in one frame. All automated checks still passed.
- Evidence: 2026-12-13 v2 lock-frame contact sheet (frames 344-358)
- Adjustment: after a callout locks, draw the locked measurement (value and geometry at the lock snapshot), carried with a stable anchor (the nucleus). Review lock and transition frames on a contact sheet as well as running the checks.
- Scope: project
- Status: provisional
- Outcomes: +2026-12-13

### P-04 · Check for jumps as well as stillness
- Observation: the motion check only caught frames that were too static. Three one-frame cuts passed every check:
  - a teaser jumping back to t = 0;
  - the camera snapping to the result framing as the motion stopped;
  - the end card darkening instantly.
- Evidence: 2026-12-15, the user's playback screenshot at 16 s. On the old cut, frame-change ratios to the neighbours' median were 21.8x, 11.5x and 15.3x; everything else was at most 1.1x.
- Adjustment: any change between sections (camera, brightness, playback speed) eases over several frames, and check_cut fails a frame change above 3x its neighbours.
- Scope: project
- Status: provisional
- Outcomes: +2026-12-15
