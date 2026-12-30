# Crabville Generator: user manual

Crabville Generator plans 3D-printable aquarium rock work. You lay pieces out on a plan of your tank, stack pieces on their pads,
make your own variations, check that everything still fits together, and send plates to your printers.

The screenshots below are from the running app with the bundled pieces and a few test pieces and printers.

> **Browser version** (<https://crabville.hessfamily.info>): the same app, running inside the page with nothing to install. It does everything
> in this manual except section 4's *Build print files*, sending to printers, and the Printers, Print profiles and Slicer settings. Instead,
> use **Export layout (3MF)** (the pins come as a separate STL) or **Download model** on a selected piece, then slice the files in your own
> slicer, or press **Open in PrusaSlicer**. Your pieces, layouts and settings live in that browser only: use **Settings, About, Download a
> backup** now and then. The first visit downloads about 40 MB and takes up to a minute; large pieces take a few minutes to generate.

## 1. The planner

![The planner](manual/01-planner.jpg)

- **Left:** the piece catalog. *Base* pieces go on the tank floor (**Add to tank**). Cap pieces stack on a base piece's pads.
  **Import a model...** brings in your own pieces. **manage pieces** opens the settings page.
- **Centre, top:** the tank plan seen from above, front glass at the bottom. Set the inside size of your tank at the top.
  Drag a base piece to move it. `[` and `]` turn the selected piece 15 degrees, arrow keys nudge it 5 mm, Delete removes it.
- **Centre, bottom:** a 3D view of the same layout (drag to orbit, right-drag to pan, wheel to zoom).
- **Right:** the selected piece, then the **Build** panel.

Layouts can be saved by name (top right) and loaded again.

## 2. Stacking pieces

Base pieces have dashed outlines on top: their pads. Click one.

![Choosing a piece for a pad](manual/02-pad-menu.jpg)

The menu lists pieces that fit that pad size (S, M or L), including a plain **Finish cap**. Empty pads are finished with a cap
automatically when **finish empty pads with a cap** is ticked.

Pieces are held together with printed pins (**add pins**, diameter and length are set in the Build panel).

![A piece stacked on a pad](manual/03-stacked-verify.jpg)

Pieces you imported yourself show a verification result when selected (here: "warn", see section 6).

## 3. Variations and your own tunnels

Select a piece to change how it is generated.

![Piece options](manual/04-piece-options.jpg)

- **texture**: strata or smooth.
- **variation**: a number. 0 is the tested design. **random** picks a new number, which gives a different shape of the same piece.
- **Draw tunnels**: opens the tunnel editor.
- **Download model...**: exports the piece (section 5).
- **Save as new piece...**: keeps this variation or tunnel design as a new library piece.

Variations other than 0 and drawn tunnels are not part of the tested set. The app tells you so and runs its checks on them
when you build.

### The tunnel editor

Press **Draw tunnels**. The piece opens in an editor with a drawing plane at a chosen height (**Drawing level**, in mm, bottom left).
Drag on the plane to draw the floor of the selected tunnel; the tunnel is shown as a coloured tube with a line down its centre.
**New tunnel** starts another one in a new colour. Each tunnel has its own width and its own start and end style.

- Change the **Drawing level** and keep drawing: the tunnel ramps between levels. Different tunnels can sit at different heights.
- Start or finish a stroke **outside** the rock to make an opening there. An end **inside** the rock is a dead end.
- A tunnel that crosses another one joins it.
- With **draw** switched off, dragging orbits the view instead (right-drag pans, the wheel zooms). **show tunnel tubes** turns the
  tubes off so only the centre lines show.

Three tunnels drawn at different heights: a long branching one (blue), a short one (purple) joining it, and a zig-zag (orange).

![Three tunnels drawn](manual/05-tunnels-drawn.jpg)

The same tunnels over the piece. The piece is cut open a little above the drawing level so you can see where you are drawing;
move the level to the top to see the whole piece.

![Tunnels over the cut-open piece](manual/06-tunnels-over-piece.jpg)

![Tunnels over the whole piece](manual/07-tunnels-piece-top.jpg)

Press **Preview** to carve the real result (a few seconds). Green ends are openings, red ends are dead ends. The preview also
reports problems such as a tunnel running into a pin socket or breaking through a pad floor, or it says "No problems found".
Orbit around the carved piece to check it from every side.

![Preview, front](manual/08-preview-front.jpg)

![Preview, from above](manual/09-preview-above.jpg)

![Preview, side](manual/10-preview-side.jpg)

![Preview, side 2](manual/11-preview-side-2.jpg)

![Preview, side 3](manual/12-preview-side-3.jpg)

**Done** keeps the tunnels (the piece then shows "Draw tunnels (3)" and is marked as an untested design), **Cancel** discards
them. Use **Save as new piece...** to keep the result as a library piece.

## 4. Build and send to a printer

Press **Build print files**. The app checks each piece, packs the parts onto plates for the selected print profile, and
slices them with PrusaSlicer. Generating large pieces takes minutes the first time; results are cached.

![Plates after a build](manual/15-plates-send.jpg)

Each plate offers:

- **3MF**: the plate as a project file.
- **Open in PrusaSlicer**: opens the plate in PrusaSlicer (see below).
- **bgcode** (or gcode): the sliced file.
- A printer drop-down and **Send**: uploads the file to that printer. Only printers set to the same print profile are listed.
  Sending only uploads: nothing starts printing.

**Open in PrusaSlicer** uploads the 3MF to the PrusaSlicer service run by Printables (`slicer.printables.com`), which keeps the
file for 30 minutes and returns a link that opens it in your slicer. The app asks before the first use.

## 5. Take a piece out, change it, bring it back

Select a piece and press **Download model...**.

![Download result](manual/13-download-model.jpg)

You get a 3MF (each part is a separate object) and an STL, in millimetres, in assembled orientation. Edit it in any slicer or
CAD tool, then use **Import a model...**.

![Import wizard](manual/14-import-wizard.jpg)

- A model from **Download model** is recognised by a short token in the object names (`[cv:xxxxxxxx:main]`) and lined up
  against your original export, even if you moved or turned it.
- Anything else is lined up using the **seat** size you choose (the bottom 3 mm must fit an S, M or L footprint with two pin
  holes). **stands on the tank floor** makes it a base piece. **Pads** lets other pieces stack on it.
- **Supports**, **finish caps look**, and **save as** (a new piece, or replace one of yours; the old version is kept in the
  history) are set at the bottom.
- The right side shows a 3D preview and the verification report.

More detail: [round-trip.md](round-trip.md) and [making-pieces.md](making-pieces.md).

## 6. What the checks mean

Every import, every build and every export is checked. The report lists passed checks, warnings and failures.

- **Closed solid**: the model has no holes in its surface.
- **Separate bodies**: more than one loose body is a warning; floating bodies print loose or fall off.
- **Fits the print bed**.
- **Seat checks**: bottom at z = 0, the bottom 3 mm fits the footprint, the bottom is solid, both pin sockets are in place.
- **Pad checks**: a solid floor, a clear recess, pin sockets below.

A piece with a failure can still be imported as a plain decoration (**Import without stacking**), but it is not offered as
stackable.

## 7. Settings

Open **Settings** at the top right of the planner.

### Printers and print profiles

![Settings: printers and profiles](manual/16-settings-printers.jpg)

Add as many printers as you have (**Add a printer**): PrusaLink, OctoPrint or Moonraker, with address and key. **Test**
checks the connection. Keys are stored on your computer and never sent back to the browser.

A **print profile** is a PrusaSlicer config (printer, filament and print settings in one file). The bundled one is a Prusa MK4S
with a 0.4 mm high-flow nozzle and PETG. To use another printer or filament, set it up in PrusaSlicer, use *File, Export, Export
Config*, and add the `.ini` here. The bed size is read from the file. Each printer is assigned a profile; a build is sliced for
one profile and offers only the printers on it.

### Pieces

![Settings: pieces](manual/17-settings-pieces.jpg)

Built-in pieces can be hidden (layouts that already use them keep working). Your own pieces can be renamed or deleted, and show
their last verification result.

### Tank and slicer

![Settings: tank and slicer](manual/18-settings-tank-slicer.jpg)

Set the default tank size (the inside size is what the pieces must fit) and, if PrusaSlicer is not found automatically, the
command to run it.
