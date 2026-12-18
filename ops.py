# SPDX-License-Identifier: GPL-3.0-or-later
"""Operators of Material ID Pass."""

import os

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper

from . import core


def _report_apply(op, scene, rep):
    parts = [f"{rep['materials']} materials"]
    if rep.get("object_groups"):
        parts.append(f"{rep['object_groups']} object colors")
    op.report({"INFO"}, "Material ID Pass ready: " + ", ".join(parts))
    if rep.get("skipped_materials"):
        op.report({"WARNING"}, f"{len(rep['skipped_materials'])} linked materials could not "
                               "get an ID color (make them local first)")
    if rep.get("skipped_objects"):
        op.report({"WARNING"}, f"{rep['skipped_objects']} linked objects have no Object ID color")
    if not core.engine_supported(scene):
        op.report({"WARNING"}, "Switch the render engine to Cycles or EEVEE, then press Update")
    elif rep.get("unlinked"):
        op.report({"WARNING"}, "Could not connect: " + ", ".join(rep["unlinked"]))


class MATID_OT_setup(Operator):
    bl_idname = "matid.setup"
    bl_label = "Set Up Material ID Pass"
    bl_description = ("Give every material an ID color (AOV), add the AOVs to the view layers "
                      "and a File Output branch to the compositor. Every render then also "
                      "saves the ID images. Run again to pick up new materials and objects")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        st = core.settings(scene)
        if not core.wanted_passes(st):
            self.report({"ERROR"}, "Enable Material ID or Object ID first")
            return {"CANCELLED"}
        _report_apply(self, scene, core.apply(scene))
        return {"FINISHED"}


class MATID_OT_remove(Operator):
    bl_idname = "matid.remove"
    bl_label = "Remove Material ID Pass"
    bl_description = ("Delete the ID nodes from all materials, the ID AOVs, the object ID "
                      "colors and the compositor branch")
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Remove Material ID Pass?",
            message="ID colors are deleted. Undo brings them back.", confirm_text="Remove")

    def execute(self, context):
        rep = core.remove(context.scene)
        self.report({"INFO"}, f"Removed ID nodes from {rep['materials']} materials")
        return {"FINISHED"}


class MATID_OT_reassign_colors(Operator):
    bl_idname = "matid.reassign_colors"
    bl_label = "Shuffle Colors"
    bl_description = "Give new, clearly different ID colors (replaces manual edits)"
    bl_options = {"REGISTER", "UNDO"}

    target: EnumProperty(
        name="Shuffle",
        items=[
            ("MATERIAL", "Material Colors", "New colors for every material"),
            ("OBJECT", "Object Colors", "New colors for every object group"),
            ("BOTH", "All Colors", "New colors for materials and objects"),
        ],
        default="MATERIAL")

    def execute(self, context):
        scene = context.scene
        st = core.settings(scene)
        st.seed += 1
        if self.target in {"MATERIAL", "BOTH"} and st.use_material:
            core.sync_materials(scene, st, reassign=True)
        if self.target in {"OBJECT", "BOTH"} and st.use_object:
            core.sync_object_colors(scene, st, reassign=True)
        return {"FINISHED"}


class MATID_OT_select_material_users(Operator):
    bl_idname = "matid.select_material_users"
    bl_label = "Select Objects Using Material"
    bl_description = "Select the objects that use the material highlighted in the list"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        st = core.settings(context.scene)
        mats = bpy.data.materials
        return context.mode == "OBJECT" and 0 <= st.material_index < len(mats)

    def execute(self, context):
        st = core.settings(context.scene)
        mat = bpy.data.materials[st.material_index]
        hits = 0
        for ob in context.view_layer.objects:
            use = any(s.material == mat for s in ob.material_slots)
            if use and ob.visible_get():
                ob.select_set(True)
                hits += 1
                context.view_layer.objects.active = ob
            elif ob.select_get():
                ob.select_set(False)
        self.report({"INFO"}, f"{hits} visible objects use {mat.name}")
        return {"FINISHED"}


class MATID_OT_export_legend(Operator, ExportHelper):
    bl_idname = "matid.export_legend"
    bl_label = "Export Color Legend"
    bl_description = "Save a CSV listing every ID color (hex and 0-255 RGB) and what it belongs to"

    filename_ext = ".csv"
    filter_glob: StringProperty(default="*.csv", options={"HIDDEN"})

    def invoke(self, context, event):
        scene = context.scene
        st = core.settings(scene)
        directory, prefix = core.output_target(scene, st)
        folder = bpy.path.abspath(directory)
        if folder and not folder.startswith("//"):
            self.filepath = os.path.join(folder, prefix + "ID_legend.csv")
        return super().invoke(context, event)

    def execute(self, context):
        scene = context.scene
        rows = core.legend_rows(scene, core.settings(scene))
        n = core.write_legend(self.filepath, rows)
        self.report({"INFO"}, f"Wrote {n} colors to {self.filepath}")
        return {"FINISHED"}


class MATID_OT_viewport_preview(Operator):
    bl_idname = "matid.viewport_preview"
    bl_label = "Preview in Viewport"
    bl_description = "Show an ID pass (or the normal image) in the rendered 3D viewport"
    bl_options = {"REGISTER"}

    pass_name: EnumProperty(
        name="Pass",
        items=[
            (core.AOV_MATERIAL, "Material ID", ""),
            (core.AOV_OBJECT, "Object ID", ""),
            ("COMBINED", "Beauty", "Back to the normal rendered image"),
        ])

    def execute(self, context):
        areas = ([context.area] if context.area and context.area.type == "VIEW_3D"
                 else [a for a in context.screen.areas if a.type == "VIEW_3D"])
        if not areas:
            self.report({"ERROR"}, "No 3D Viewport open")
            return {"CANCELLED"}
        cycles = context.scene.render.engine == "CYCLES"
        if cycles and self.pass_name != "COMBINED":
            # Cycles' viewport pass list is fixed (no AOVs) in Blender 5.2.
            self.report({"ERROR"}, "The Cycles viewport cannot show AOVs. Use EEVEE for a "
                                   "live preview, or render (F12) and pick the pass in the "
                                   "Image Editor")
            return {"CANCELLED"}
        for area in areas:
            shading = area.spaces.active.shading
            if self.pass_name == "COMBINED":
                shading.render_pass = "COMBINED"
                if hasattr(shading, "cycles"):
                    shading.cycles.render_pass = "COMBINED"
            else:
                shading.type = "RENDERED"
                if not _set_view_pass(shading, shading, self.pass_name):
                    self.report({"ERROR"}, f"{self.pass_name} is not available in this "
                                           "viewport: press Update")
                    return {"CANCELLED"}
            area.tag_redraw()
        return {"FINISHED"}


def _set_view_pass(target, shading, name):
    try:                                     # Blender 5.x lists AOVs by name
        target.render_pass = name
        return True
    except TypeError:
        pass
    try:                                     # older layout: generic AOV + name
        shading.aov_name = name
        target.render_pass = "AOV"
        return True
    except TypeError:
        return False


classes = (
    MATID_OT_setup,
    MATID_OT_remove,
    MATID_OT_reassign_colors,
    MATID_OT_select_material_users,
    MATID_OT_export_legend,
    MATID_OT_viewport_preview,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
