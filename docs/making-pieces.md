# Making your own pieces

Pieces stack with **pins**: a pad on one piece and the seat of the next share a footprint and two socket holes.

| size | footprint (approx.) | sockets (x, y) |
|------|--------------------|----------------|
| S | ellipse, 64 × 52 mm | (-20, 0) and (20, 0) |
| M | rounded, 92 × 66 mm | (-20, 0) and (20, 0) |
| L | rounded, 114 × 86 mm | (-40, 24) and (36, 24) |

Footprints are slightly irregular outlines (see `crabrock.py`, `FP`). Do not trace them: generate the kit.

```sh
python -m crabville.kit my-kit      # seat_S/M/L.stl and pad_cutter_S/M/L.stl
```

* **A piece that stacks on a pad** (`seat_<n>.stl`): union it at the bottom of your model, centred on the origin, bottom at z = 0.
  Keep the lowest 3 mm inside the outline. The sockets are Ø 8.2 mm, 8 mm deep.
* **A piece that carries others** (`pad_cutter_<n>.stl`): move the cutter to the pad height inside your model and subtract it.
  Report the pad as (size, x, y, z, recess).
* **A piece for the tank floor** needs no seat. A base may also have a seat (it then also fits on a pad).
* Two-part pieces (walls + lid) are imported as two objects; the lid is printed upside down.
* Millimetres, one solid per part, no inverted normals. Overhangs: print as is, or choose automatic supports on import
  (support enforcers you paint in PrusaSlicer are kept).

Import with *Import a model*. The wizard shows the model placed in its frame, the verification report, and what to fix.
Pad coordinates are in the piece's own frame (origin at the footprint centre, z = 0 at the bottom).
