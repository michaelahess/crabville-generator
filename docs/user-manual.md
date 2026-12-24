# Crabville Generator: user manual

Crabville Generator plans 3D-printable aquarium rock work. You lay pieces out on a plan of your tank, stack pieces on their pads,
make your own variations, check that everything still fits together, and send plates to your printers.

The screenshots below are from the running app with the bundled pieces and a few test pieces and printers.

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

![Drawing a tunnel](manual/05-tunnel-draw.jpg)

The piece is shown cut open just above the drawing level. Drag on it to draw the tunnel floor at that level. Change the
level and draw again to ramp up or down. Start or finish a stroke outside the rock to make an opening; a stroke ending inside the
rock is a dead end. Crossing another tunnel joins it. Choose the width and the end style (cave mouth and so on) per tunnel.

Press **Preview** to see the real result.

![Tunnel preview](manual/06-tunnel-preview.jpg)

Green ends are openings, red ends are dead ends. The app also reports problems with pin sockets, pad floors and slope. **Done**
keeps the tunnel, **Cancel** discards it.

## 4. Build and send to a printer

Press **Build print files**. The app checks each piece, packs the parts onto plates for the selected print profile, and
slices them with PrusaSlicer. Generating large pieces takes minutes the first time; results are cached.

![Plates after a build](manual/09-plates-send.jpg)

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

![Download result](manual/07-download-model.jpg)

You get a 3MF (each part is a separate object) and an STL, in millimetres, in assembled orientation. Edit it in any slicer or
CAD tool, then use **Import a model...**.

![Import wizard](manual/08-import-wizard.jpg)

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

![Settings: printers and profiles](manual/10-settings-printers.jpg)

Add as many printers as you have (**Add a printer**): PrusaLink, OctoPrint or Moonraker, with address and key. **Test**
checks the connection. Keys are stored on your computer and never sent back to the browser.

A **print profile** is a PrusaSlicer config (printer, filament and print settings in one file). The bundled one is a Prusa MK4S
with a 0.4 mm high-flow nozzle and PETG. To use another printer or filament, set it up in PrusaSlicer, use *File, Export, Export
Config*, and add the `.ini` here. The bed size is read from the file. Each printer is assigned a profile; a build is sliced for
one profile and offers only the printers on it.

### Pieces

![Settings: pieces](manual/11-settings-pieces.jpg)

Built-in pieces can be hidden (layouts that already use them keep working). Your own pieces can be renamed or deleted, and show
their last verification result.

### Tank and slicer

![Settings: tank and slicer](manual/12-settings-tank-slicer.jpg)

Set the default tank size (the inside size is what the pieces must fit) and, if PrusaSlicer is not found automatically, the
command to run it.
