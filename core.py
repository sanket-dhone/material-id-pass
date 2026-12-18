# SPDX-License-Identifier: GPL-3.0-or-later
"""Core logic of Material ID Pass (no UI code here).

How the pass is made, KeyShot "clown pass" style:
  * every material gets a small frame of nodes: RGB color -> AOV Output "MaterialID".
    The color is flat and unlit, written at the first camera hit only, so the pass is
    antialiased against the background but shows no shading or reflections.
  * the optional "ObjectID" pass uses an Attribute node (type Object) that reads the
    custom property ``matid_color`` written on every object.
  * every rendered view layer gets matching AOV entries, and the scene compositor gets a
    Render Layers -> File Output branch, so each render (F12, animation, command line)
    also writes the ID images next to the beauty.

Everything the add-on creates is named with the ``MatID_`` prefix so it can be found,
updated and removed again without touching the user's own nodes.
"""

import colorsys
import csv
import os
import random

import bpy

AOV_MATERIAL = "MaterialID"
AOV_OBJECT = "ObjectID"
PASSES = (AOV_MATERIAL, AOV_OBJECT)
OBJ_PROP = "matid_color"          # object custom property holding the Object ID color (linear)

OWN = "MatID_"                    # prefix of every node this add-on creates
N_FRAME = "MatID_Frame"
N_RGB = "MatID_Color"
N_ATTR = "MatID_ObjectColor"
N_CUT = "MatID_AlphaCut"
N_CUT_MAT = "MatID_CutMaterial"
N_CUT_OBJ = "MatID_CutObject"
N_AOV = {AOV_MATERIAL: "MatID_AOV_Material", AOV_OBJECT: "MatID_AOV_Object"}
TREE_FLAG = "matid_created"       # custom property on a compositor tree created by the add-on

SUPPORTED_ENGINES = {"CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}
GEOMETRY_TYPES = {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME"}

# file_format key -> (Blender file_format, color_depth, extension)
FORMATS = {
    "PNG16": ("PNG", "16", ".png"),
    "PNG8": ("PNG", "8", ".png"),
    "TIFF16": ("TIFF", "16", ".tif"),
    "EXR": ("OPEN_EXR", "16", ".exr"),
}


# --------------------------------------------------------------------------- colors

def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c):
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1.0 / 2.4) - 0.055


def to_linear(srgb):
    return tuple(srgb_to_linear(c) for c in srgb)


def to_srgb(linear):
    return tuple(linear_to_srgb(c) for c in linear[:3])


def to_255(srgb):
    return tuple(int(round(c * 255.0)) for c in srgb[:3])


def to_hex(srgb):
    return "#%02X%02X%02X" % to_255(srgb)


def _distance(a, b):
    """Weighted RGB distance ("redmean"), close enough to perceptual for picking IDs."""
    r = (a[0] + b[0]) * 0.5
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return ((2.0 + r) * dr * dr + 4.0 * dg * dg + (3.0 - r) * db * db) ** 0.5


class Palette:
    """Hands out clearly different sRGB colors (best-candidate sampling).

    Each new color is the candidate farthest from every color already in use and from
    the black background, so the first colors are maximally spread and later ones fill
    the gaps. Colors are snapped to 8-bit sRGB so files and legend match exactly.
    """

    CANDIDATES = 48

    def __init__(self, used=(), seed=0):
        self.used = [tuple(c[:3]) for c in used]
        self.rng = random.Random(seed)

    def next(self):
        avoid = self.used + [(0.0, 0.0, 0.0)]
        best, best_d = None, -1.0
        for _ in range(self.CANDIDATES):
            h = self.rng.random()
            s = self.rng.uniform(0.35, 1.0)
            v = self.rng.uniform(0.45, 1.0)
            c = tuple(round(x * 255.0) / 255.0 for x in colorsys.hsv_to_rgb(h, s, v))
            d = min(_distance(c, u) for u in avoid)
            if d > best_d:
                best, best_d = c, d
        self.used.append(best)
        return best


# --------------------------------------------------------------------------- helpers

def settings(scene):
    return scene.matid_pass


def wanted_passes(st):
    out = []
    if st.use_material:
        out.append(AOV_MATERIAL)
    if st.use_object:
        out.append(AOV_OBJECT)
    return out


def engine_supported(scene):
    return scene.render.engine in SUPPORTED_ENGINES


def is_editable_material(mat):
    return (mat.library is None and mat.override_library is None
            and not getattr(mat, "is_grease_pencil", False)
            and mat.node_tree is not None)


def material_color_node(mat):
    nt = mat.node_tree
    return nt.nodes.get(N_RGB) if nt is not None else None


def _abs_location(node):
    return tuple(getattr(node, "location_absolute", node.location))


def _set_abs_location(node, xy):
    if hasattr(node, "location_absolute"):
        node.location_absolute = xy
    else:
        node.location = xy


def _free_spot(nt, below=False):
    """Location to the right of (or below) the user's own nodes."""
    others = [_abs_location(n) for n in nt.nodes
              if not n.name.startswith(OWN) and n.type != "FRAME"]
    if not others:
        return (0.0, 0.0)
    if below:
        return (min(p[0] for p in others), min(p[1] for p in others) - 500.0)
    return (max(p[0] for p in others) + 350.0, max(p[1] for p in others))


def _set(obj, attr, value):
    """Set only when different: keeps the depsgraph quiet and avoids update loops."""
    if getattr(obj, attr) != value:
        setattr(obj, attr, value)
        return True
    return False


def _used_materials(scene):
    used = set()
    for ob in scene.objects:
        for slot in ob.material_slots:
            if slot.material is not None:
                used.add(slot.material)
    return used


# --------------------------------------------------------------------------- materials

def _follow(sock):
    """The output socket feeding ``sock`` (reroutes skipped), or None."""
    for _ in range(64):
        if not sock.is_linked:
            return None
        link = sock.links[0]
        if not link.is_valid or link.is_muted:
            return None
        if link.from_node.type == "REROUTE":
            sock = link.from_node.inputs[0]
            continue
        return link.from_socket
    return None


def _surface_alpha(nt):
    """Where the material's opacity comes from: (socket, value, invert) or None if opaque.

    Recognises the usual set-ups: Principled BSDF Alpha, a Mix Shader with a Transparent
    BSDF on one side, and a plain Transparent BSDF.
    """
    out = nt.get_output_node("CYCLES") or nt.get_output_node("ALL")
    if out is None:
        return None
    src = _follow(out.inputs["Surface"])
    if src is None:
        return None
    node = src.node
    if node.bl_idname == "ShaderNodeBsdfPrincipled":
        a = node.inputs["Alpha"]
        s = _follow(a)
        if s is not None:
            return (s, None, False)
        return (None, a.default_value, False) if a.default_value < 1.0 else None
    if node.bl_idname == "ShaderNodeMixShader":
        def transparent(sock):
            s = _follow(sock)
            return s is not None and s.node.bl_idname == "ShaderNodeBsdfTransparent"
        t1, t2 = transparent(node.inputs[1]), transparent(node.inputs[2])
        if t1 == t2:
            return None
        fac = node.inputs[0]
        s = _follow(fac)
        if s is not None:                       # Fac weights the 2nd shader
            return (s, None, t2)                # transparent 2nd: opacity = 1 - Fac
        a = 1.0 - fac.default_value if t2 else fac.default_value
        return (None, a, False) if a < 1.0 else None
    if node.bl_idname == "ShaderNodeBsdfTransparent":
        return (None, 0.0, False)
    return None


def _ensure_material_nodes(mat, passes, palette, reassign, threshold=0.5):
    """Create/refresh/remove the add-on's nodes in one material. Returns True if a
    color was newly assigned."""
    nt = mat.node_tree
    nodes, links = nt.nodes, nt.links
    want_mat = AOV_MATERIAL in passes
    want_obj = AOV_OBJECT in passes

    if not passes:
        for n in [n for n in nodes if n.name.startswith(OWN)]:
            nodes.remove(n)
        return False

    rgb, att = nodes.get(N_RGB), nodes.get(N_ATTR)
    if rgb is not None:
        origin = _abs_location(rgb)
    elif att is not None:
        x, y = _abs_location(att)
        origin = (x, y + 220.0)
    else:
        origin = _free_spot(nt)
    frame = nodes.get(N_FRAME)
    if frame is None:
        frame = nodes.new("NodeFrame")
        frame.name = N_FRAME
        frame.label = "Material ID Pass"
        frame.use_custom_color = True
        frame.color = (0.32, 0.18, 0.36)
        frame.label_size = 16

    def node(name, bl_type, label, offset):
        n = nodes.get(name)
        if n is None or n.bl_idname != bl_type:
            if n is not None:
                nodes.remove(n)
            n = nodes.new(bl_type)
            n.name = name
            n.parent = frame
            _set_abs_location(n, (origin[0] + offset[0], origin[1] + offset[1]))
        n.label = label
        return n

    def drop(name):
        n = nodes.get(name)
        if n is not None:
            nodes.remove(n)

    def link(src, dst):
        if not any(l.from_socket == src for l in dst.links):
            links.new(src, dst)

    # Alpha-cut materials (labels, decals, leaves): Cycles adds the AOV of every
    # transparent surface a camera ray passes, so the ID must be zero where the material
    # is see-through. Same rule as Cycles' own ID passes: opaque from Alpha Threshold up.
    alpha = _surface_alpha(nt)
    cut = None
    if alpha is not None:
        src, value, invert = alpha
        cut = node(N_CUT, "ShaderNodeMath", "ID Only Where Opaque", (0, 200))
        cut.operation = "LESS_THAN" if invert else "GREATER_THAN"
        cut.inputs[1].default_value = (1.0 - threshold + 1e-4) if invert else (threshold - 1e-4)
        if src is not None:
            link(src, cut.inputs[0])
        else:
            for l in list(cut.inputs[0].links):
                links.remove(l)
            cut.inputs[0].default_value = value
    else:
        drop(N_CUT)

    def route(color_out, scale_name, aov, y):
        if cut is not None:
            sc = node(scale_name, "ShaderNodeVectorMath", "Cut", (220, y))
            sc.operation = "SCALE"
            link(color_out, sc.inputs[0])
            link(cut.outputs[0], sc.inputs["Scale"])
            color_out = sc.outputs[0]
        else:
            drop(scale_name)
        link(color_out, aov.inputs["Color"])

    assigned = False
    if want_mat:
        rgb = nodes.get(N_RGB)
        fresh = rgb is None
        rgb = node(N_RGB, "ShaderNodeRGB", "Material ID Color", (0, 0))
        if fresh or reassign:
            rgb.outputs[0].default_value = (*to_linear(palette.next()), 1.0)
            assigned = True
        aov = node(N_AOV[AOV_MATERIAL], "ShaderNodeOutputAOV", "Material ID", (420, 0))
        aov.aov_name = AOV_MATERIAL
        route(rgb.outputs[0], N_CUT_MAT, aov, 0)
    else:
        drop(N_RGB)
        drop(N_CUT_MAT)
        drop(N_AOV[AOV_MATERIAL])

    if want_obj:
        attr = node(N_ATTR, "ShaderNodeAttribute", "Object ID Color", (0, -220))
        attr.attribute_type = "OBJECT"
        attr.attribute_name = OBJ_PROP
        aov = node(N_AOV[AOV_OBJECT], "ShaderNodeOutputAOV", "Object ID", (420, -220))
        aov.aov_name = AOV_OBJECT
        route(attr.outputs["Color"], N_CUT_OBJ, aov, -220)
    else:
        drop(N_ATTR)
        drop(N_CUT_OBJ)
        drop(N_AOV[AOV_OBJECT])
    return assigned


def sync_materials(scene, st, reassign=False):
    passes = wanted_passes(st)
    mats = [m for m in bpy.data.materials if is_editable_material(m)]
    skipped = [m.name for m in bpy.data.materials
               if not is_editable_material(m) and not getattr(m, "is_grease_pencil", False)]
    used = [] if reassign else [to_srgb(n.outputs[0].default_value)
                                for n in (material_color_node(m) for m in mats) if n]
    palette = Palette(used, seed=st.seed)
    in_scene = _used_materials(scene)
    # materials visible in this scene get the most distinct colors
    mats.sort(key=lambda m: (m not in in_scene, m.name))
    threshold = getattr(scene.view_layers[0], "pass_alpha_threshold", 0.5)
    assigned = sum(_ensure_material_nodes(m, passes, palette, reassign, threshold)
                   for m in mats)
    return {"materials": len(mats), "assigned": assigned, "skipped_materials": skipped}


# --------------------------------------------------------------------------- objects

def group_key(ob, group_by):
    if group_by == "PARENT":
        while ob.parent is not None:
            ob = ob.parent
        return ob.name
    if group_by == "COLLECTION":
        cols = ob.users_collection
        return cols[0].name if cols else ""
    return ob.name


def sync_object_colors(scene, st, reassign=False):
    objs = [o for o in scene.objects if o.type in GEOMETRY_TYPES]
    if not st.use_object:
        return {"objects": 0}
    groups = {}
    for ob in objs:
        groups.setdefault(group_key(ob, st.object_group_by), []).append(ob)

    group_color, used = {}, []
    if not reassign:
        for key, members in groups.items():
            for ob in members:
                if OBJ_PROP in ob:
                    c = tuple(ob[OBJ_PROP])[:3]
                    group_color[key] = c
                    used.append(to_srgb(c))
                    break
    palette = Palette(used, seed=st.seed + 7919)
    for key in sorted(groups):
        if key not in group_color:
            group_color[key] = to_linear(palette.next())

    skipped = 0
    for key, members in groups.items():
        c = group_color[key]
        for ob in members:
            if ob.library is not None or ob.override_library is not None:
                skipped += 1
                continue
            cur = ob.get(OBJ_PROP)
            if cur is None or tuple(round(x, 6) for x in cur) != tuple(round(x, 6) for x in c):
                ob[OBJ_PROP] = c
                # ID properties set from Python are not seen by the live viewport until
                # the object is re-synced; a transform tag is enough and skips modifiers.
                ob.update_tag(refresh={"OBJECT"})
    return {"objects": len(objs), "object_groups": len(groups), "skipped_objects": skipped}


# --------------------------------------------------------------------------- view layers

def sync_view_layers(scene, st):
    passes = wanted_passes(st)
    for vl in scene.view_layers:
        for name in PASSES:
            aov = next((a for a in vl.aovs if a.name == name), None)
            if name in passes and aov is None:
                aov = vl.aovs.add()
                aov.name = name
                aov.type = "COLOR"
            elif name in passes:
                _set(aov, "type", "COLOR")
            elif aov is not None:
                vl.aovs.remove(aov)


# --------------------------------------------------------------------------- compositor

def rendered_layers(scene):
    return [vl for vl in scene.view_layers if vl.use]


def _new_compositor_tree(scene):
    ng = bpy.data.node_groups.new("Compositing", "CompositorNodeTree")
    ng[TREE_FLAG] = True
    ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = ng.nodes.new("CompositorNodeRLayers")
    rl.location = (-300.0, 0.0)
    out = ng.nodes.new("NodeGroupOutput")
    out.location = (200.0, 0.0)
    ng.links.new(rl.outputs["Image"], out.inputs["Image"])
    scene.compositing_node_group = ng
    return ng


def output_target(scene, st):
    """(directory, file name prefix) the ID images are written to."""
    if st.output_location == "RENDER":
        path = scene.render.filepath
        cut = max(path.rfind("/"), path.rfind("\\"))
        directory, prefix = path[:cut + 1], path[cut + 1:]
        prefix = prefix.replace("#", "")
        if not directory:
            directory = "//"
    else:
        directory = st.directory or "//"
        prefix = st.file_prefix
        if not directory.endswith(("/", "\\")):
            directory += "\\" if "\\" in directory else "/"
    if prefix and prefix[-1] not in "_-. ":
        prefix += "_"
    return directory, prefix


def layer_prefix(scene, st, vl):
    _, prefix = output_target(scene, st)
    if len(rendered_layers(scene)) > 1:
        prefix += vl.name + "_"
    return prefix


def example_output_path(scene, st):
    directory, _ = output_target(scene, st)
    layers = rendered_layers(scene)
    passes = wanted_passes(st)
    if not layers or not passes:
        return ""
    ext = FORMATS[st.file_format][2]
    return directory + layer_prefix(scene, st, layers[0]) + passes[0] + ext


def _out_name(vl):
    return f"{OWN}Out {vl.name}"


def _rl_name(vl):
    return f"{OWN}RL {vl.name}"


def _alpha_name(vl, p):
    return f"{OWN}Alpha {vl.name} {p}"


def sync_compositor(scene, st):
    """Build or update Render Layers -> (Set Alpha) -> File Output for every rendered
    view layer. Returns the list of passes that could not be linked."""
    passes = wanted_passes(st)
    ng = scene.compositing_node_group
    if ng is None:
        if not passes:
            return []
        ng = _new_compositor_tree(scene)
    nodes, links = ng.nodes, ng.links

    frame = nodes.get(N_FRAME)
    if frame is None:
        origin = _free_spot(ng, below=True)
        frame = nodes.new("NodeFrame")
        frame.name = N_FRAME
        frame.label = "Material ID Pass"
        frame.use_custom_color = True
        frame.color = (0.32, 0.18, 0.36)
        frame.label_size = 16
    else:
        kids = [n for n in nodes if n.parent == frame and n.name.startswith(OWN + "RL")]
        origin = _abs_location(kids[0]) if kids else _free_spot(ng, below=True)

    keep, unlinked = {N_FRAME}, []
    for i, vl in enumerate(rendered_layers(scene)):
        y = origin[1] - i * 420.0

        rl = nodes.get(_rl_name(vl))
        if rl is None:
            rl = nodes.new("CompositorNodeRLayers")
            rl.name = _rl_name(vl)
            rl.parent = frame
            _set_abs_location(rl, (origin[0], y))
        rl.label = f"ID Passes: {vl.name}"
        if rl.scene != scene:
            rl.scene = scene
        rl.layer = vl.name          # also refreshes the AOV sockets
        keep.add(rl.name)

        fo = nodes.get(_out_name(vl))
        if fo is None:
            fo = nodes.new("CompositorNodeOutputFile")
            fo.name = _out_name(vl)
            fo.parent = frame
            _set_abs_location(fo, (origin[0] + 520.0, y))
            fo.width = 260.0
        fo.label = f"Save ID Passes: {vl.name}"
        keep.add(fo.name)

        items = fo.file_output_items
        for item in [it for it in items if it.name not in passes]:
            items.remove(item)

        for j, p in enumerate(passes):
            if items.get(p) is None:
                items.new("RGBA", p)
            src = rl.outputs.get(p)
            if src is None or not src.enabled:
                unlinked.append(f"{vl.name}: {p}")
                continue
            if st.transparent:
                sa = nodes.get(_alpha_name(vl, p))
                if sa is None:
                    sa = nodes.new("CompositorNodeSetAlpha")
                    sa.name = _alpha_name(vl, p)
                    sa.parent = frame
                    _set_abs_location(sa, (origin[0] + 280.0, y - j * 160.0))
                sa.label = f"{p} Alpha"
                sa.inputs["Type"].default_value = "Replace Alpha"
                keep.add(sa.name)
                if not any(l.from_socket == src for l in sa.inputs["Image"].links):
                    links.new(src, sa.inputs["Image"])
                if not sa.inputs["Alpha"].is_linked:
                    links.new(rl.outputs["Alpha"], sa.inputs["Alpha"])
                src = sa.outputs["Image"]
            dst = fo.inputs[p]
            if not any(l.from_socket == src for l in dst.links):
                links.new(src, dst)

    for n in [n for n in nodes if n.name.startswith(OWN) and n.name not in keep]:
        nodes.remove(n)
    if not passes:
        remove_compositor(scene)
        return []
    sync_output(scene, st)
    return unlinked


def sync_output(scene, st):
    """Push folder, name and format settings into the File Output nodes."""
    ng = scene.compositing_node_group
    if ng is None:
        return
    directory, _ = output_target(scene, st)
    file_format, depth, _ext = FORMATS[st.file_format]
    for vl in rendered_layers(scene):
        fo = ng.nodes.get(_out_name(vl))
        if fo is None:
            continue
        _set(fo, "mute", not st.save_files)
        _set(fo, "directory", directory)
        _set(fo, "file_name", layer_prefix(scene, st, vl))
        _set(fo, "use_file_extension", True)
        f = fo.format
        _set(f, "media_type", "IMAGE")
        _set(f, "file_format", file_format)
        _set(f, "color_mode", "RGBA" if st.transparent else "RGB")
        _set(f, "color_depth", depth)
        if file_format == "OPEN_EXR":
            _set(f, "exr_codec", "ZIP")
        _neutral_color_management(fo, f)
        for item in fo.file_output_items:
            _set(item, "override_node_format", False)


def _neutral_color_management(fo, f):
    """Exact ID colors whatever the scene's view transform (AgX, Filmic, looks...).

    Saving "as render" with a Standard view override is the path that keeps the colors
    exact AND writes correct straight-alpha edges. With save_as_render off, Blender 5.2
    un-premultiplies 16-bit PNG/TIFF after the sRGB encode, which blows out edge colors.
    """
    _set(fo, "save_as_render", True)
    _set(f, "color_management", "OVERRIDE")
    vs = f.view_settings
    _set(vs, "view_transform", "Standard")
    _set(vs, "look", "None")
    _set(vs, "exposure", 0.0)
    _set(vs, "gamma", 1.0)
    _set(vs, "use_curve_mapping", False)
    if hasattr(vs, "use_white_balance"):
        _set(vs, "use_white_balance", False)
    ds = f.display_settings
    if ds.display_device != "sRGB":
        try:
            ds.display_device = "sRGB"
        except TypeError:
            pass


def remove_compositor(scene):
    ng = scene.compositing_node_group
    if ng is None:
        return
    for n in [n for n in ng.nodes if n.name.startswith(OWN)]:
        ng.nodes.remove(n)
    if ng.get(TREE_FLAG):
        rest = {n.bl_idname for n in ng.nodes}
        if rest <= {"CompositorNodeRLayers", "NodeGroupOutput"}:
            scene.compositing_node_group = None
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)


# --------------------------------------------------------------------------- top level

def apply(scene, reassign=False):
    """Set up or refresh everything. Safe to call repeatedly; keeps existing colors
    unless ``reassign`` is True."""
    st = settings(scene)
    report = {}
    report.update(sync_materials(scene, st, reassign=reassign))
    report.update(sync_object_colors(scene, st, reassign=reassign))
    sync_view_layers(scene, st)
    report["unlinked"] = sync_compositor(scene, st)
    st.is_setup = bool(wanted_passes(st))
    return report


def remove(scene):
    """Remove every node, AOV and property the add-on created."""
    st = settings(scene)
    n_mat = 0
    for mat in bpy.data.materials:
        if not is_editable_material(mat):
            continue
        own = [n for n in mat.node_tree.nodes if n.name.startswith(OWN)]
        for n in own:
            mat.node_tree.nodes.remove(n)
        n_mat += bool(own)
    n_obj = 0
    for ob in bpy.data.objects:
        if ob.library is None and OBJ_PROP in ob:
            del ob[OBJ_PROP]
            n_obj += 1
    for vl in scene.view_layers:
        for a in [a for a in vl.aovs if a.name in PASSES]:
            vl.aovs.remove(a)
    remove_compositor(scene)
    st.is_setup = False
    return {"materials": n_mat, "objects": n_obj}


def status(scene, st):
    """Cheap health check for the panel: what an Update would fix."""
    passes = wanted_passes(st)
    out = {"missing_materials": 0, "missing_objects": 0, "unlinked": 0, "no_tree": False}
    if passes:
        keys = [N_AOV[p] for p in passes]
        out["missing_materials"] = sum(
            1 for m in bpy.data.materials
            if is_editable_material(m)
            and any(m.node_tree.nodes.get(k) is None for k in keys))
    if AOV_OBJECT in passes:
        out["missing_objects"] = sum(
            1 for o in scene.objects
            if o.type in GEOMETRY_TYPES and o.library is None and OBJ_PROP not in o)
    ng = scene.compositing_node_group
    if ng is None:
        out["no_tree"] = True
        return out
    for vl in rendered_layers(scene):
        fo = ng.nodes.get(_out_name(vl))
        if fo is None:
            out["unlinked"] += len(passes)
            continue
        out["unlinked"] += sum(1 for p in passes
                               if fo.inputs.get(p) is None or not _fed_by_pass(fo.inputs[p]))
    return out


def _fed_by_pass(sock):
    """True if the socket gets a live Render Layers pass (through Set Alpha, if any)."""
    if not sock.is_linked:
        return False
    link = sock.links[0]
    if not link.is_valid or not link.from_socket.enabled:
        return False
    if link.from_node.bl_idname == "CompositorNodeSetAlpha":
        return _fed_by_pass(link.from_node.inputs["Image"])
    return link.from_node.bl_idname == "CompositorNodeRLayers"


def needs_update(stat):
    return bool(stat["missing_materials"] or stat["missing_objects"]
                or stat["unlinked"] or stat["no_tree"])


def objects_without_material(scene):
    return sum(1 for o in scene.objects
               if o.type in GEOMETRY_TYPES and not any(s.material for s in o.material_slots))


# --------------------------------------------------------------------------- legend

def legend_rows(scene, st):
    rows = []
    for mat in sorted(bpy.data.materials, key=lambda m: m.name.lower()):
        n = material_color_node(mat)
        if n is None:
            continue
        srgb = to_srgb(n.outputs[0].default_value)
        rows.append((AOV_MATERIAL, mat.name, to_hex(srgb), *to_255(srgb), mat.users))
    if st.use_object:
        groups = {}
        for ob in scene.objects:
            if OBJ_PROP in ob:
                key = group_key(ob, st.object_group_by)
                entry = groups.setdefault(key, [tuple(ob[OBJ_PROP])[:3], 0])
                entry[1] += 1
        for key in sorted(groups, key=str.lower):
            srgb = to_srgb(groups[key][0])
            rows.append((AOV_OBJECT, key, to_hex(srgb), *to_255(srgb), groups[key][1]))
    return rows


def write_legend(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pass", "name", "hex", "r", "g", "b", "users"])
        w.writerows(rows)
    return len(rows)
