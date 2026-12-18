# Material ID Pass

KeyShot-style **clown pass** for Blender 5.x (Cycles and EEVEE). Every material gets one
flat, unlit ID color. The pass comes out of the same render as the beauty image,
antialiased, and is saved next to it automatically, so you can magic-wand select parts in
Photoshop, Nuke, Fusion and similar apps.

Panel: **Properties > Output > Material ID Pass**

## Use

1. Tick **Material ID (Clown)**. Optionally tick **Object ID** for a second pass with one color
   per object, per top parent (assembly) or per collection.
2. Press **Set Up Material ID Pass**.
3. Render as usual (F12, animation or command line). Next to the render output you get
   `<name>_MaterialID.png` (and `<name>_ObjectID.png`). Animations get frame numbers:
   `<name>_MaterialID0001.png`.
4. After adding materials or objects, the panel turns red: press **Update**.

## Options

- **Save Files**: next to the render output (follows Output Properties > Output) or a custom
  folder and prefix. Formats: PNG 16-bit (default, exact colors), PNG 8-bit, TIFF 16-bit and
  OpenEXR.
- **Transparent Background**: uses the render alpha for clean edges over transparency.
  This needs Render > Film > Transparent.
- **Colors**: the list shows every material's ID color, and you can click a swatch to change
  it. **Shuffle Colors** picks new colors. **Color Legend** exports a CSV with the name, hex
  and RGB of each color.
- **Viewport Preview** (EEVEE only): shows the ID pass live in the rendered viewport.
  The Cycles viewport in Blender 5.2 cannot show AOVs. For Cycles, render with F12 and choose
  MaterialID in the Image Editor's pass menu.
- **Remove**: deletes every node, AOV, property and compositor node the add-on created.

## How it works

- Each material gets a small frame of nodes named `MatID_*`: an RGB color feeding an
  **AOV Output** named `MaterialID`. Object ID uses an Attribute node (type Object) that reads
  the object's custom property `matid_color`.
- Alpha-cut materials (labels, decals) only write their ID where they are opaque, at the
  view layer's Alpha Threshold. This is the same rule Cycles uses for its own ID passes, so a
  transparent label does not tint the part behind it.
- The compositor gets a `MatID_*` branch: Render Layers > File Output. If the scene had no
  compositor, one is created with Render Layers > Group Output, so the beauty image is
  unchanged (verified pixel-identical).
- The files are saved with an explicit Standard view transform, so the colors are exact even
  when the scene uses AgX or Filmic with a look.

## Notes and limits

- Objects without a material stay black in the pass.
- Linked (library) materials and objects cannot be edited and are reported.
- PNG 8-bit: the scene's Dither setting adds ±1 noise. Use PNG 16-bit, or set Dither to 0.
- With "Next to Render Output", a path given with `blender -o` on the command line is not
  followed. Use a custom folder for farm renders.

Tests: `material_id_pass_tests/headless_test.py` (74 checks, renders and reads back the pixels)
and `gui_test.py` (throwaway window: panel states, viewport preview, remove confirmation).

## Requirements

Blender 5.0 or newer.

## Install

1. On this page, click **Code > Download ZIP**.
2. In Blender: **Edit > Preferences > Get Extensions**, open the drop-down at the top right,
   choose **Install from Disk...** and pick the downloaded ZIP (no need to unzip it).

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

Made by Sanket Dhone, developed with Claude Code.
