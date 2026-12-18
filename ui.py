# SPDX-License-Identifier: GPL-3.0-or-later
"""Panels of Material ID Pass: Properties > Output > Material ID Pass."""

import bpy
from bpy.types import Panel, UIList

from . import core


class MATID_UL_materials(UIList):
    """bpy.data.materials, showing only materials that carry an ID color."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index):
        node = core.material_color_node(item)
        row = layout.row(align=True)
        split = row.split(factor=0.72, align=True)
        split.label(text=item.name, icon="MATERIAL")
        if node is not None:
            split.prop(node.outputs[0], "default_value", text="")

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        helper = bpy.types.UI_UL_list
        if self.filter_name:
            flags = helper.filter_items_by_name(
                self.filter_name, self.bitflag_filter_item, items, "name",
                reverse=self.use_filter_invert)
        else:
            flags = [self.bitflag_filter_item] * len(items)
        for i, mat in enumerate(items):
            if core.material_color_node(mat) is None:
                flags[i] = 0
        order = helper.sort_items_by_name(items, "name") if self.use_filter_sort_alpha else []
        return flags, order


class _Base:
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "output"


class MATID_PT_main(_Base, Panel):
    bl_label = "Material ID Pass"

    def draw_header(self, context):
        self.layout.label(icon="NODE_MATERIAL")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        scene = context.scene
        st = core.settings(scene)

        col = layout.column(heading="Passes")
        col.prop(st, "use_material", text="Material ID (Clown)")
        col.prop(st, "use_object", text="Object ID")
        sub = col.column()
        sub.active = st.use_object
        sub.prop(st, "object_group_by")

        if not core.engine_supported(scene):
            box = layout.box()
            box.alert = True
            box.label(text="Needs Cycles or EEVEE (Workbench has no AOVs)", icon="ERROR")

        if not st.is_setup:
            row = layout.row()
            row.scale_y = 1.5
            row.enabled = bool(core.wanted_passes(st))
            row.operator("matid.setup", icon="NODE_MATERIAL")
            layout.label(text="Adds a small ID node frame to every material", icon="INFO")
            return

        stat = core.status(scene, st)
        if core.needs_update(stat):
            box = layout.box()
            box.alert = True
            col = box.column(align=True)
            n = stat["missing_materials"]
            if n:
                col.label(text=f"{n} material{'s' if n > 1 else ''} without an ID yet",
                          icon="ERROR")
            n = stat["missing_objects"]
            if n:
                col.label(text=f"{n} object{'s' if n > 1 else ''} without an ID color yet",
                          icon="ERROR")
            if stat["unlinked"] or stat["no_tree"]:
                col.label(text="Compositor output is not connected", icon="ERROR")
            row = box.row()
            row.scale_y = 1.3
            row.operator("matid.setup", text="Update", icon="FILE_REFRESH")
        else:
            msg = ("Saved with every render" if st.save_files
                   else "Rendered as AOVs (file saving off)")
            layout.label(text=msg, icon="CHECKMARK")

        if not scene.render.use_compositing and st.save_files:
            box = layout.box()
            box.alert = True
            box.label(text="Post Processing > Compositing is off: no ID files are saved",
                      icon="ERROR")
            box.prop(scene.render, "use_compositing")

        bare = core.objects_without_material(scene)
        if bare:
            layout.label(text=f"{bare} object{'s' if bare > 1 else ''} without a material "
                              "stay black in the pass", icon="INFO")

        row = layout.row(align=True)
        if not core.needs_update(stat):
            row.operator("matid.setup", text="Update", icon="FILE_REFRESH")
        row.operator("matid.remove", text="Remove", icon="TRASH")


class _Sub(_Base):
    bl_parent_id = "MATID_PT_main"

    @classmethod
    def poll(cls, context):
        return core.settings(context.scene).is_setup


class MATID_PT_output(_Sub, Panel):
    bl_label = "Save Files"

    def draw_header(self, context):
        self.layout.prop(core.settings(context.scene), "save_files", text="")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        scene = context.scene
        st = core.settings(scene)
        layout.active = st.save_files

        layout.prop(st, "output_location")
        if st.output_location == "CUSTOM":
            layout.prop(st, "directory")
            layout.prop(st, "file_prefix")
        layout.prop(st, "file_format")
        layout.prop(st, "transparent")

        if st.transparent and not scene.render.film_transparent:
            box = layout.box()
            box.label(text="Film is opaque: background stays black", icon="INFO")
            box.prop(scene.render, "film_transparent", text="Film Transparent")
        if st.file_format == "PNG8" and scene.render.dither_intensity > 0.0:
            box = layout.box()
            box.label(text="Dither adds ±1 noise to 8-bit ID colors", icon="ERROR")
            box.label(text="Use PNG 16-bit, or set Dither to 0:")
            box.prop(scene.render, "dither_intensity", text="Dither")

        example = core.example_output_path(scene, st)
        if example:
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Saves, for example:")
            col.label(text=example)
            if example.startswith("//") and not bpy.data.filepath:
                col.label(text="Save the .blend first ('//' is relative to it)", icon="ERROR")


class MATID_PT_colors(_Sub, Panel):
    bl_label = "Colors"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        st = core.settings(scene)
        if st.use_material:
            row = layout.row()
            row.template_list("MATID_UL_materials", "", bpy.data, "materials",
                              st, "material_index", rows=5)
            side = row.column(align=True)
            side.operator("matid.select_material_users", text="", icon="RESTRICT_SELECT_OFF")
        row = layout.row(align=True)
        row.operator_menu_enum("matid.reassign_colors", "target", text="Shuffle Colors",
                               icon="FILE_REFRESH")
        row.operator("matid.export_legend", text="Color Legend", icon="EXPORT")


class MATID_PT_viewport(_Sub, Panel):
    bl_label = "Viewport Preview"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        st = core.settings(context.scene)
        if context.scene.render.engine == "CYCLES":
            col = self.layout.column(align=True)
            col.label(text="The Cycles viewport cannot show AOVs.", icon="INFO")
            col.label(text="Render (F12), then pick MaterialID in the Image Editor's")
            col.label(text="pass menu, or switch to EEVEE for a live preview.")
            return
        row = self.layout.row(align=True)
        if st.use_material:
            row.operator("matid.viewport_preview", text="Material ID",
                         icon="MATERIAL").pass_name = core.AOV_MATERIAL
        if st.use_object:
            row.operator("matid.viewport_preview", text="Object ID",
                         icon="OBJECT_DATA").pass_name = core.AOV_OBJECT
        row.operator("matid.viewport_preview", text="Beauty",
                     icon="SHADING_RENDERED").pass_name = "COMBINED"
        self.layout.label(text="Viewport uses the scene's view transform; files are exact",
                          icon="INFO")


classes = (
    MATID_UL_materials,
    MATID_PT_main,
    MATID_PT_output,
    MATID_PT_colors,
    MATID_PT_viewport,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
