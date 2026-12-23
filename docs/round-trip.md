# Edit a piece elsewhere and bring it back

1. Pick the piece, set texture/variation, draw tunnels if you like. Press **Download model...** The result is a 3MF (every part as a
   separate object) and STL files, millimetres, in the assembled orientation.
2. Open the 3MF in your slicer or CAD. Move it, cut it, add bumps. Keep the object **names** if you can: they carry a short
   token (`[cv:xxxxxxxx:main]`) that identifies the export. Save as 3MF (or STL).
3. **Import a model...** and choose the file. With the token the piece is lined up against your original export (rigid fit that
   ignores the geometry you changed). Without it, choose a *seat* size and the bottom is lined up with that footprint, or choose a piece to
   *compare with*.
4. Read the report. Fix and re-import, or **Import without stacking** to keep it as a decoration.
5. *Save as* a new piece, or replace one of your own (the previous version is kept under `library/<id>/.history/`).

Layouts that use a replaced piece keep working. A piece used in a layout that you delete disappears from that layout on load, with a message.

To reuse pieces in a bigger design, **Export layout (3MF)** writes every placed piece at its place in the tank.
