# FreeCAD-HVAC

FreeCAD-HVAC is a FreeCAD workbench for designing HVAC duct networks. You draw the duct routes; the workbench works
out how they connect, builds the ducts and fittings from a library, calculates airflow and pressure drop, and sizes
the ducts.

Requires FreeCAD 1.0 or later (developed and tested on FreeCAD 1.1). The software is alpha: documents and libraries
made with an earlier version may need to be rebuilt (see [`CHANGELOG.md`](CHANGELOG.md)).


## Workflow

1. **Create Network** and set its system type (Supply, Return, Exhaust or Outdoor air). One network is one system.
2. Draw the routes with sketches, lines or curves (**New Sketch**, **New Straight**, **New Curved**).
3. The workbench parses the routes into ducts and junctions, picks a fitting for each junction from the network's
   library, and builds the geometry. Editing a route later updates the ducts and fittings that depend on it.
4. Change what you need: sizes and parameters in the property editor, the fitting or duct type with **Edit Type**,
   dampers and other in-line devices with **Edit Inline Components**, materials with **Edit Material**, and the
   air direction with **Edit Directions**.
5. **Add Equipment** places a library unit by its centre or attaches one of its ports to a duct end.
   **Create Custom Equipment** and **Create Custom Fitting** add ports to your own models. A duct drawn to end on
   a port connects to it. For an existing unit, select it and use **Edit Equipment Attachment** under **Edit Tools**.
   Choose **New attachment** or select a saved attachment to edit. Pick an orange duct end in the 3D view or by name
   in the list. When attaching, set **Rotation about duct axis** to turn the unit around the connected port.
6. Set the design flow at each terminal, then run **Calculate Airflow** and **Size Ducts**. Results show in the 3D
   view and in tables you can export to a spreadsheet.
7. Select ducts, fittings, walls or slabs, then choose **Create Openings** in the HVAC sidebar.
8. **Export IFC** writes the networks and optional BIM objects to an IFC4 file. Set a network's `Level` to a BIM
   building storey to place its ducts on that storey.

A sample network is in [`examples/HVAC_network_sample_1.FCStd`](examples/HVAC_network_sample_1.FCStd).

**Create Junction** merges selected route points or junctions into one logical junction. If a selection includes
both ends of a segment, choose different points so the duct remains connected to two distinct nodes.

## Features

**Ducts and fittings**
- Round, rectangular and oval ducts, straight, curved and flexible.
- Fittings for every kind of junction: elbows (radius, mitered, with turning or splitter vanes), offsets,
  transitions, tees, wyes, lateral tees, taps (straight, saddle, shoe; side- or face-mounted), crosses, double
  wyes and plenums.
- Terminals: diffusers, grilles and registers with a drawn face, entries, exits, hoods, end caps, and the
  connection to equipment.
- In-line devices: dampers (with blades and an operator), fire dampers, VAV boxes, silencers, filters, coils,
  access doors and flexible connectors.
- Each duct and fitting is built from construction layers (sheet-metal wall, insulation), each with its own
  material from FreeCAD's material database, and features such as flanges. Layers and features can be hidden with
  **Layer Visibility**.
- A fitting that cannot be built is drawn as a marker, and its `GeometryError` property says why.

**Analysis**
- Airflow in every duct from the terminal design flows, pressure drop of every duct and fitting, pressure along
  each path, the critical path, and the balancing each path needs.
- Fitting losses from the SMACNA HVAC Systems Duct Design loss tables (14-9 to 14-18), all digitised. A lookup
  outside the printed range is reported as an approximation. See [loss coverage](docs/loss-coverage.md).
- Duct sizing by constant velocity, constant friction rate or static regain, with per-duct overrides. By default
  the size changes only at straight-through junctions, and the sizer suggests where to add reducers.
- Friction by Darcy-Weisbach (Altshul-Tsal or Colebrook), a CSV chart or a formula; duct roughness comes from the
  wall material.

**Wall and slab openings**

Select ducts, fittings, BIM walls or slabs and use **Create Openings** or **Remove Openings** in the HVAC
sidebar, menu or toolbar. The sidebar shows the **Openings** group whenever the selection includes an eligible
object. You can work from a wall or slab with no active HVAC network.

- A source-only selection checks the selected ducts and fittings against the document's hosts. A host-only
  selection checks the selected walls and slabs against the document's ducts and fittings. A mixed selection
  limits the operation to the selected sources and hosts.
- Each command runs in one undo step and reports created, removed and skipped counts in the Report view.
  Repeating creation preserves existing openings and their settings. Remove Openings also accepts openings
  directly and uses their saved links, including when the duct has moved or the opening is disabled.
- Straight duct openings follow the trimmed, offset duct, including inclined runs. The default is the duct's
  profile with 25 mm clearance per side. Edit **Opening Shape**, **Clearance** and **Include Insulation** in
  the property editor. A forced circular opening encloses all four corners of a rectangular duct.
- Fitting openings follow the solid exterior of the outermost applicable construction layer. Separate features
  such as flanges, actuators and retaining frames are excluded. A fitting with **Installation Clearance** supplies
  the initial clearance for new openings. Otherwise the fitting clearance starts at 0 mm.
- When a wall straddles a duct-to-fitting joint, create both openings to cut the portions occupied by each.
  A fitting opening suppresses a duct opening it already covers. Fire-damper openings also block adjacent duct
  cuts that would extend the same penetration, preserving a partial-depth recess. The Report view identifies
  fittings whose layers cannot form a solid envelope.
- The translucent cyan overlay shows the penetration at the host and can be picked in 3D. Use
  **Layer Visibility → Show openings** to show or hide all overlays in the document. The setting
  survives save and reopen. Use **Enabled** on an individual opening to control its wall or slab cut and IFC void.

**IFC export**

When BIM objects are available, **Export IFC** offers three scopes.

- **Networks only** exports selected networks, or all networks if none are selected.
- **Networks and selected BIM objects** includes the selected walls, slabs or building groups alongside those
  networks. Select the host to include its enabled openings.
- **All networks and building** includes every network and the document's BIM objects with IFC types.

The command uses FreeCAD's BIM exporter for building geometry and adds the network relationships to the same
IFC4 file. BIM writes `IfcOpeningElement` and `IfcRelVoidsElement` for supported host representations, including
extruded walls and slabs. Other representations can contain the cut in their geometry alone. Groups containing
both HVAC and building objects are flattened with a warning to avoid exporting ducts twice.

- IFC4 export of ducts, fittings, terminals, in-line devices and equipment, each with its IFC class and predefined
  type (`IfcDuctSegment`, `IfcDuctFitting`, `IfcAirTerminal`, `IfcDamper`, `IfcAirTerminalBox`, ...).
- Ports with flow direction and the connections between them, one distribution system per network, a type object
  per library type, and property sets with the section, construction layers and calculated results.
- Insulation, liner and jacket layers as separate coverings; materials and colours from the layer materials.
- Elements keep their GUIDs from one export to the next.
- Needs IfcOpenShell and the BIM workbench set to IFC4. The workbench writes the elements with the BIM exporter,
  then adds the MEP data.

**Libraries**

Ducts and fittings come from libraries of type definitions, not from code in the workbench. Four libraries ship:

- `smacna`: sheet-metal types with walls, insulation and flanges, for day-to-day modelling.
- `builtin_basic`: the same set of types in a simpler build.
- `samples`: examples of the other ways a library can make geometry (PartScript, FCStd templates, BREP/STEP files).
- `fcstd_ducts`: ducts, flexible ducts, radius elbows and transitions (round, rectangular, flat oval and mixed) built from the
  parametric duct models of the [FreeCAD-library](https://github.com/Francisco-Rosa/FreeCAD-library/tree/master/HVAC/Ducts)
  (CC-BY 3.0); other junctions get markers.

New types, profiles and parameters are added as library data. See
[Writing an HVAC library](docs/library-guide.md), the [type-def reference](docs/type-def-reference.md) and the
[library API reference](docs/library-api.md).

## Screenshots

A supply network with an air handling unit, SMACNA fittings, terminals and in-line devices:

![Duct network with an air handling unit, fittings and terminals](screenshots/screenshot1.png)

Terminals and fittings up close: a square ceiling diffuser, a round diffuser, a grille, a plenum and
flanged joints:

![Diffusers, grille, plenum and flanged joints](screenshots/screenshot2.png)

Routes drawn as a sketch or as Draft lines; the ducts and fittings follow the routes:

![Routing with a sketch](screenshots/screenshot7.png)
![Routing with Draft lines](screenshots/screenshot8.png)

Size Ducts, here with pressure-balanced static regain:

![Size Ducts panel](screenshots/screenshot3.png)

Calculate Airflow results in the 3D view: velocity on the ducts, flow rate and pressure at the junction ports,
with warnings and result tables in the panel:

![Duct velocities after Calculate Airflow](screenshots/screenshot4.png)
![Flow rate and pressure at junction ports](screenshots/screenshot5.png)

Layers, with insulation visible:

![Ducts with their insulation layer visible](screenshots/screenshot6.png)

## Installation

The workbench is a standard FreeCAD addon. Install it in one of these ways, then restart FreeCAD and pick **HVAC**
in the workbench selector.

**With the Addon Manager (custom repository)**

1. In FreeCAD, open **Edit → Preferences → Addon Manager** (on macOS, **FreeCAD → Settings**).
2. Under **Custom repositories**, click the **+** button and add `https://github.com/Francisco-Rosa/FreeCAD-HVAC` with
   branch `main`. Click **OK**.
3. Open **Tools → Addon manager**, find **HVAC** in the list and click **Install**.

**Manually**

1. Find your FreeCAD `Mod` folder. To print it, run `print(FreeCAD.getUserAppDataDir() + "Mod")` in FreeCAD's
   Python console. Usual locations:
   - Linux: `~/.local/share/FreeCAD/Mod`
   - macOS: `~/Library/Application Support/FreeCAD/Mod`
   - Windows: `%APPDATA%\FreeCAD\Mod`
2. Clone the repository into that folder:

   ```
   cd <your Mod folder>
   git clone https://github.com/Francisco-Rosa/FreeCAD-HVAC.git HVAC
   ```

   Or download the repository as a ZIP file and unpack it to `Mod/HVAC`. The folder must contain `package.xml`
   directly.
3. Restart FreeCAD.

To update a manual install, run `git pull` in the `HVAC` folder.

IFC export is optional. It needs IfcOpenShell and the BIM workbench (see [Features](#features)).

## Design goals

- [x] Duct routing from sketches, lines and curves.
- [x] Detailing of rectangular, round and oval ducts and fittings: construction layers, insulation, flanges.
- [x] Library of air-side components: diffusers, grilles, registers, dampers, intake and exhaust accessories, VAV
      boxes, AHUs and fans.
- [x] Pressure drop from terminal flow rates, with static pressure at every node.
- [x] Automatic sizing by constant friction, constant velocity and static regain.
- [ ] Fan curves and the fan's operating point.
- [ ] Duct leakage.
- [ ] Bill of quantities.
- [ ] Imperial units in the analysis.
- [x] BIM data: IFC4 export with ports, systems and materials.
- [ ] Custom-profile ducts and duct supports.
- [ ] Looped networks, thermal and acoustic calculations.
- [ ] Piping.

## Known limitations

- Networks must be trees: looped networks are not solved.
- SMACNA tables 14-14 I to M (wyes with a 45 degree collar, conical main) are digitised, but no fitting builds those
  shapes yet. Crosses have no SMACNA table and use a decomposed loss, reported as an approximation.
- Static regain applies only where the sizing sections meet, not within a section.
- A radiussed offset given a length too short for its arcs is refused, with a message saying how long it must be.
- IFC export writes no standard `Pset_*` property sets yet, only the workbench's own `HVAC_*` sets. Insulation is
  exported as a mesh where IfcOpenShell cannot convert its exact shape.

## For developers

[`ARCHITECTURE.md`](ARCHITECTURE.md) describes the workbench, library type selection, and the sync and analysis flows.
See [Checking performance changes](ARCHITECTURE.md#checking-performance-changes) for startup, restore, and sync benchmarks.
Coding and testing rules are in [`AGENTS.md`](AGENTS.md). Run `python3 -m pytest -q tests` from the repository root.
