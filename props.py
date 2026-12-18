# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene settings of Material ID Pass."""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup

from . import core


def _upd_passes(self, context):
    if self.is_setup:
        core.apply(self.id_data)


def _upd_group(self, context):
    if self.is_setup and self.use_object:
        core.sync_object_colors(self.id_data, self, reassign=True)


def _upd_compositor(self, context):
    if self.is_setup:
        core.sync_compositor(self.id_data, self)


def _upd_output(self, context):
    if self.is_setup:
        core.sync_output(self.id_data, self)


class MATID_Settings(PropertyGroup):
    is_setup: BoolProperty(default=False, options={"HIDDEN"})

    use_material: BoolProperty(
        name="Material ID",
        description="KeyShot-style clown pass: one flat, unlit color per material",
        default=True, update=_upd_passes)
    use_object: BoolProperty(
        name="Object ID",
        description="A second pass with one flat color per object, top parent or collection",
        default=False, update=_upd_passes)
    object_group_by: EnumProperty(
        name="Group By",
        description="Which objects share one color in the Object ID pass",
        items=[
            ("OBJECT", "Object", "Every object gets its own color"),
            ("PARENT", "Top Parent", "Each assembly (top-level parent with all its children) "
                                     "gets one color"),
            ("COLLECTION", "Collection", "All objects in the same collection share one color"),
        ],
        default="OBJECT", update=_upd_group)

    save_files: BoolProperty(
        name="Save with Every Render",
        description="Write the ID images whenever the scene is rendered (F12, animation, "
                    "command line). Off keeps the passes viewable in the Image Editor only",
        default=True, update=_upd_output)
    output_location: EnumProperty(
        name="Location",
        items=[
            ("RENDER", "Next to Render Output",
             "Same folder and name as Output Properties > Output, plus the pass name"),
            ("CUSTOM", "Custom Folder", "Choose a folder and a file name prefix"),
        ],
        default="RENDER", update=_upd_output)
    directory: StringProperty(
        name="Folder", subtype="DIR_PATH", default="//ID_passes/", update=_upd_output)
    file_prefix: StringProperty(
        name="Name Prefix", description="Put in front of the pass name. Path templates such "
                                        "as {blend_name} work", default="", update=_upd_output)
    file_format: EnumProperty(
        name="Format",
        items=[
            ("PNG16", "PNG 16-bit", "Exact flat colors with clean antialiased edges (recommended)"),
            ("PNG8", "PNG 8-bit", "Smallest files. The scene's Dither setting adds +-1 noise "
                                  "unless Dither is 0"),
            ("TIFF16", "TIFF 16-bit", "Exact flat colors, opens everywhere"),
            ("EXR", "OpenEXR (half float)", "Linear float colors for compositing apps"),
        ],
        default="PNG16", update=_upd_output)
    transparent: BoolProperty(
        name="Transparent Background",
        description="Use the render's alpha so edges blend into transparency instead of black. "
                    "Needs Render Properties > Film > Transparent",
        default=False, update=_upd_compositor)

    seed: IntProperty(name="Color Seed", default=0, min=0, options={"HIDDEN"})
    material_index: IntProperty(options={"HIDDEN"})


def register():
    bpy.utils.register_class(MATID_Settings)
    bpy.types.Scene.matid_pass = bpy.props.PointerProperty(type=MATID_Settings)


def unregister():
    del bpy.types.Scene.matid_pass
    bpy.utils.unregister_class(MATID_Settings)
