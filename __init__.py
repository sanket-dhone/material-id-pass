# SPDX-License-Identifier: GPL-3.0-or-later
"""Material ID Pass: a KeyShot-style "clown pass" for Cycles and EEVEE.

Every material gets one flat, unlit ID color (optionally a second pass with one color per
object, assembly or collection). The colors are written as render AOVs, so they come out
of the same render as the beauty image, antialiased, and a compositor File Output saves
them next to the render. Use them in Photoshop / Nuke / Fusion to select parts by color.

Panel: Properties > Output > Material ID Pass.
"""

import bpy
from bpy.app.handlers import persistent

from . import core, ops, props, ui


@persistent
def _follow_render_path(scene, depsgraph):
    """Keep "Next to Render Output" in step when the render output path changes."""
    st = getattr(scene, "matid_pass", None)
    if st is None or not st.is_setup or st.output_location != "RENDER":
        return
    if bpy.app.is_job_running("RENDER"):
        return
    try:
        core.sync_output(scene, st)
    except Exception as exc:  # never break the depsgraph update chain
        print("Material ID Pass: could not sync output path:", exc)


def register():
    props.register()
    ops.register()
    ui.register()
    bpy.app.handlers.depsgraph_update_post.append(_follow_render_path)


def unregister():
    if _follow_render_path in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_follow_render_path)
    ui.unregister()
    ops.unregister()
    props.unregister()
