"""Blender 4.3+ Add-on for Simpsons: Hit & Run Pure3D (.p3d) Asset & Map Editing."""

bl_info = {
    "name": "Simpsons: Hit & Run P3D Tools",
    "author": "SHAR Modern Tooling",
    "version": (1, 0, 0),
    "blender": (4, 3, 0),
    "location": "File > Import/Export & View3D > Sidebar > SHAR",
    "description": "Import, edit, and export SHAR Pure3D (.p3d) assets, collisions, and map entities via 32-bit toollib bridge",
    "category": "Import-Export",
}

import bpy
from bpy.props import StringProperty
from bpy.types import AddonPreferences

from . import bridge, props, ui


class SHARAddonPreferences(AddonPreferences):
    bl_idname = __package__

    bridge_exe: StringProperty(
        name="p3d_bridge.exe Path",
        description="Path to the 32-bit p3d_bridge.exe compiled against SHAR toollib",
        subtype="FILE_PATH",
        default=bridge.DEFAULT_BRIDGE_EXE,
    )
    cli_tools_dir: StringProperty(
        name="Pure3D CLI Tools Folder",
        description="Folder containing p3d2dsg.exe, p3dgendsg.exe, roadOptimizer.exe, etc.",
        subtype="DIR_PATH",
        default=bridge.DEFAULT_CLI_TOOLS_DIR,
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "bridge_exe")
        layout.prop(self, "cli_tools_dir")


def register():
    bpy.utils.register_class(SHARAddonPreferences)
    props.register()
    ui.register()


def unregister():
    ui.unregister()
    props.unregister()
    bpy.utils.unregister_class(SHARAddonPreferences)
