# Crabville Generator

Plan a modular rock habitat (made for vampire crabs, good for any terrarium or aquarium) from stackable,
3D-printable pieces. Place pieces in a top-down tank plan, stack them on each other's pads, generate random
variations, draw your own tunnels, bring back models you changed in a slicer or CAD, then slice the plates and send
them to one or more printers.

* Built-in starter set: tunnel bases, caps, a cave base, terraces, boulder piles, two grottos, finish caps (generated
  from code, so every piece can be re-rolled with a new random variation and a texture: `strata` or `smooth`).
* **Your own pieces**: *Save as new piece* on a variation (random seed, tunnels) or *Import a model* (STL/3MF).
  Every piece is **verified** before it is accepted (see below), so it still stacks.
* **Round trip**: *Download model* (3MF/STL, assembled orientation) → change it in PrusaSlicer, Orca, Fusion, Blender...
  → *Import a model*. Your export is recognised and put back in place automatically.
* **Printers**: Settings page, any number of printers (PrusaLink, OctoPrint, Moonraker/Klipper), a *Send* drop-down on every plate.
  Files are uploaded only; nothing starts printing.
* **Open in PrusaSlicer** button on every plate and export 3MF (Windows, macOS, Linux). It uses the
  [Printables slicer import service](https://slicer.printables.com/developers): clicking it uploads that 3MF to slicer.printables.com,
  which keeps it for 30 minutes, and opens it in PrusaSlicer. The app asks before the first upload; nothing is sent otherwise.
  Files over 100 MB can't use it (download the 3MF instead).
* **Print profiles**: bundled Prusa MK4S / PETG profile, or add your own PrusaSlicer config per printer type.

Status: v0.1. The built-in design and the PrusaLink path were used for real. OctoPrint and Moonraker uploads are
covered by tests against a mock server, not yet by real printers. Bambu Lab printers are not supported (they need a different
file format and protocol).

## Install

Needs Python 3.10+ and, to slice, [PrusaSlicer](https://www.prusa3d.com/prusaslicer/) (found automatically; without it
plates are still packed and written as 3MF files).

```sh
./run.sh                      # first run creates .venv and installs requirements
# or: pip install -r requirements.txt && python -m crabville
```

Open http://127.0.0.1:8096. On first start it builds the previews of the built-in pieces (about a minute). Generating a piece
for printing takes 1-3 minutes the first time (then cached).

Settings: `CRABVILLE_DATA` (data folder, default `~/.crabville`), `CRABVILLE_LISTEN` (default `127.0.0.1:8096`),
`CRABVILLE_PASSWORD` (HTTP basic auth, user `crab`), `CRABVILLE_ALLOWED_HOSTS` (extra Host names behind a proxy),
`CRABVILLE_SLICER` (slicer command).

**Security:** there are no user accounts. By default it listens on this computer only. If you listen on a network address, set
`CRABVILLE_PASSWORD` and use HTTPS (a reverse proxy), because the app stores printer API keys and can send files to your printers.
Keys are kept in `DATA/secrets/` (mode 0600), are never returned by the API and never logged.

## How verification works

A piece is usable when every part is a closed, correctly oriented solid, and it keeps the **interface contract** that lets pieces stack:

* **Seat** (bottom of a stacking piece): bottom at z = 0; the first 3 mm fit inside the S/M/L footprint outline; mostly solid;
  two Ø 8.2 mm × 8 mm pin sockets in place.
* **Pad** (a place something stacks): a clear recess (or flat top) of the footprint size, solid floor, two sockets below it.
* Also: units sanity (a model exported in inches is caught), fits the print bed, stray floating bodies, walls/lid not overlapping.

The checks are geometric, so they apply equally to generated, imported and slicer-edited pieces. They are calibrated on the generator's
own pieces (all pass) and `tests/test_verify.py` breaks pieces on purpose (blocked socket, wide plug, bored-out bottom, lifted, wrong units,
holes, inside-out) and expects each to fail. A piece that fails only the interface checks can still be saved as a stand-alone
decoration. Passing is no guarantee that it prints well: look at the slice.

A visual walkthrough with screenshots is in [docs/user-manual.md](docs/user-manual.md).

See [docs/making-pieces.md](docs/making-pieces.md) to design your own, and [docs/round-trip.md](docs/round-trip.md) for the edit-and-import workflow.

## Tests

```sh
pip install pytest && python -m pytest tests
```

## License

[PolyForm Noncommercial 1.0.0](LICENSE): free for personal, hobby, educational, research and charitable use, and for modifying
and sharing under the same terms; **commercial use is not allowed** (for example selling the software, or selling prints made with
it as a business). This is a source-available license, not an OSI "open source" one. Contact the author for commercial licensing.
The bundled three.js (`crabville/static/vendor`) is MIT licensed.

<!-- Printables ownership verification: keep this link in place, Printables re-checks it daily -->
Printables: https://www.printables.com/app/m78e6R6
