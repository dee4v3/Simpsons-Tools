"""Blender 4.3+ Operators and 3D Viewport UI panels for SHAR Asset & Map Editing."""

import json
import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator, Panel
from bpy_extras.io_utils import ExportHelper, ImportHelper
from mathutils import Vector

from .bridge import inspect_p3d
from .exporter import export_p3d
from .importer import (
    _make_unit_box_mesh,
    _make_unit_circle_mesh,
    _make_unit_cylinder_mesh,
    _make_unit_sphere_mesh,
    import_p3d,
)


def _cursor_loc(context):
    return context.scene.cursor.location.copy()


def _select_only(context, obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    context.view_layer.objects.active = obj


# ---------------------------------------------------------------------------
# Import / Export / Inspect Operators
# ---------------------------------------------------------------------------

class SHAR_OT_import_p3d(Operator, ImportHelper):
    bl_idname = "shar.import_p3d"
    bl_label = "Import SHAR Pure3D (.p3d)"
    bl_description = "Import meshes, textures, shaders, collisions, locators, roads, fences, and ped paths from a SHAR .p3d file"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".p3d"
    filter_glob: StringProperty(default="*.p3d", options={"HIDDEN"})

    import_textures: BoolProperty(name="Import Textures", default=True)
    import_meshes: BoolProperty(name="Import Meshes", default=True)
    import_collisions: BoolProperty(name="Import Collisions", default=True)
    import_locators: BoolProperty(name="Import Locators & Triggers", default=True)
    import_roads: BoolProperty(name="Import Roads & Intersections", default=True)
    import_fences: BoolProperty(name="Import Fences", default=True)
    import_pedpaths: BoolProperty(name="Import Ped Paths", default=True)
    set_as_base: BoolProperty(
        name="Set as Base P3D (Patch Mode)",
        description="Store this file path as the Base P3D so exporting patches only modified chunks",
        default=True,
    )

    def execute(self, context):
        try:
            counts, summary = import_p3d(
                context,
                self.filepath,
                import_textures=self.import_textures,
                import_meshes=self.import_meshes,
                import_collisions=self.import_collisions,
                import_locators=self.import_locators,
                import_roads=self.import_roads,
                import_fences=self.import_fences,
                import_pedpaths=self.import_pedpaths,
                set_as_base=self.set_as_base,
            )
            self.report({"INFO"}, f"Imported P3D: {summary}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"P3D Import failed: {exc}")
            return {"CANCELLED"}


class SHAR_OT_export_p3d(Operator, ExportHelper):
    bl_idname = "shar.export_p3d"
    bl_label = "Export SHAR Pure3D (.p3d)"
    bl_description = "Export SHAR meshes, shaders, textures, collisions, and map entities to a .p3d file"
    bl_options = {"REGISTER"}

    filename_ext = ".p3d"
    filter_glob: StringProperty(default="*.p3d", options={"HIDDEN"})

    export_scope: EnumProperty(
        name="Scope",
        items=[
            ("SCENE", "Entire Scene", "Export all SHAR objects in the scene"),
            ("SELECTED", "Selected Objects", "Export only selected objects and their children"),
            ("ACTIVE_COLLECTION", "Active Collection", "Export active collection"),
        ],
        default="SCENE",
    )
    use_base_p3d: BoolProperty(
        name="Patch Base P3D (--base)",
        description="Preserve untouched chunks from the Scene's Base P3D file",
        default=True,
    )
    run_p3d2dsg: BoolProperty(name="Post: p3d2dsg", default=False)
    run_p3dgendsg: BoolProperty(name="Post: p3dgendsg", default=False)
    run_road_optimizer: BoolProperty(name="Post: roadOptimizer", default=False)

    def invoke(self, context, event):
        ss = context.scene.shar_scene
        self.export_scope = ss.export_scope
        self.use_base_p3d = ss.use_base_p3d
        self.run_p3d2dsg = ss.run_p3d2dsg
        self.run_p3dgendsg = ss.run_p3dgendsg
        self.run_road_optimizer = ss.run_road_optimizer
        return super().invoke(context, event)

    def execute(self, context):
        try:
            ss = context.scene.shar_scene
            pack_msg, post_msgs = export_p3d(
                context,
                self.filepath,
                scope=self.export_scope,
                use_base_p3d=self.use_base_p3d,
                base_p3d=ss.source_p3d,
                run_p3d2dsg=self.run_p3d2dsg,
                run_p3dgendsg=self.run_p3dgendsg,
                run_road_optimizer=self.run_road_optimizer,
            )
            self.report({"INFO"}, pack_msg)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"P3D Export failed: {exc}")
            return {"CANCELLED"}


class SHAR_OT_inspect_p3d(Operator, ImportHelper):
    bl_idname = "shar.inspect_p3d"
    bl_label = "Inspect SHAR P3D Chunks"
    bl_description = "Print a summary of all Pure3D / SHAR chunks in a .p3d file"

    filename_ext = ".p3d"
    filter_glob: StringProperty(default="*.p3d", options={"HIDDEN"})

    def execute(self, context):
        try:
            info = inspect_p3d(self.filepath)
            summary = info.get("summary", {})
            parts = [f"{k}: {v}" for k, v in sorted(summary.items())]
            msg = f"{info.get('subchunk_count', 0)} chunks | " + ", ".join(parts)
            print(json.dumps(info, indent=2))
            self.report({"INFO"}, msg[:240])
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Inspect failed: {exc}")
            return {"CANCELLED"}


# ---------------------------------------------------------------------------
# Map Editor Creation Operators
# ---------------------------------------------------------------------------

class SHAR_OT_add_locator(Operator):
    bl_idname = "shar.add_locator"
    bl_label = "Add WB Locator"
    bl_description = "Create a new SHAR WorldBuilder Locator at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        loc_type = context.scene.shar_scene.add_locator_type
        obj = bpy.data.objects.new(f"SHAR_Locator_{loc_type}", None)
        obj.empty_display_type = "ARROWS"
        obj.empty_display_size = 1.5
        obj.location = _cursor_loc(context)
        context.collection.objects.link(obj)
        so = obj.shar_object
        so.shar_kind = "LOCATOR"
        so.p3d_name = obj.name
        so.locator_type = loc_type
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_add_trigger(Operator):
    bl_idname = "shar.add_trigger"
    bl_label = "Add Trigger Volume"
    bl_description = "Create a Box or Sphere Trigger Volume (parented to active Locator if selected)"
    bl_options = {"REGISTER", "UNDO"}

    trigger_type: EnumProperty(
        name="Shape",
        items=[("1", "Box", "Box Trigger"), ("0", "Sphere", "Sphere Trigger")],
        default="1",
    )

    def execute(self, context):
        active = context.active_object
        parent_loc = active if (active and active.shar_object.shar_kind == "LOCATOR") else None
        mesh = _make_unit_sphere_mesh("_SHAR_UnitSphere") if self.trigger_type == "0" else _make_unit_box_mesh("_SHAR_UnitBox")
        obj = bpy.data.objects.new("SHAR_Trigger", mesh)
        obj.location = parent_loc.location.copy() if parent_loc else _cursor_loc(context)
        obj.scale = (5.0, 5.0, 5.0)
        obj.display_type = "WIRE"
        context.collection.objects.link(obj)
        if parent_loc is not None:
            obj.parent = parent_loc
            obj.matrix_parent_inverse = parent_loc.matrix_world.inverted()
        so = obj.shar_object
        so.shar_kind = "TRIGGER_VOLUME"
        so.p3d_name = obj.name
        so.trigger_type = self.trigger_type
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_add_spline(Operator):
    bl_idname = "shar.add_spline"
    bl_label = "Add Spline / Rail Cam"
    bl_description = "Create a SHAR 3D Spline (parented to active Locator if selected)"
    bl_options = {"REGISTER", "UNDO"}

    with_rail_cam: BoolProperty(name="Include Rail Cam", default=True)

    def execute(self, context):
        active = context.active_object
        parent_loc = active if (active and active.shar_object.shar_kind == "LOCATOR") else None
        base = _cursor_loc(context)
        cd = bpy.data.curves.new("SHAR_Spline", type="CURVE")
        cd.dimensions = "3D"
        sp = cd.splines.new("POLY")
        sp.points.add(2)
        sp.points[0].co = (0.0, 0.0, 0.0, 1.0)
        sp.points[1].co = (0.0, 10.0, 0.0, 1.0)
        sp.points[2].co = (10.0, 20.0, 0.0, 1.0)
        obj = bpy.data.objects.new("SHAR_Spline", cd)
        obj.location = base
        context.collection.objects.link(obj)
        if parent_loc is not None:
            obj.parent = parent_loc
            obj.matrix_parent_inverse = parent_loc.matrix_world.inverted()
        so = obj.shar_object
        so.shar_kind = "SPLINE"
        so.p3d_name = obj.name
        so.has_rail_cam = self.with_rail_cam
        so.rail_name = obj.name
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_add_collision(Operator):
    bl_idname = "shar.add_collision"
    bl_label = "Add Collision Volume"
    bl_description = "Create a SHAR Collision Object (or add a volume child to the active Collision Object)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        shape = context.scene.shar_scene.add_collision_shape
        active = context.active_object
        parent_col = None
        if active:
            if active.shar_object.shar_kind == "COLLISION":
                parent_col = active
            elif active.shar_object.shar_kind == "COLLISION_VOLUME" and active.parent:
                parent_col = active.parent

        if parent_col is None:
            parent_col = bpy.data.objects.new("COL_NewStaticPhys", None)
            parent_col.empty_display_type = "PLAIN_AXES"
            parent_col.location = _cursor_loc(context)
            context.collection.objects.link(parent_col)
            pso = parent_col.shar_object
            pso.shar_kind = "COLLISION"
            pso.p3d_name = "NewStaticPhys"
            pso.dsg_type = "static_phys_dsg"
            pso.col_static = True

        if shape == "sphere":
            me = _make_unit_sphere_mesh("_SHAR_UnitSphere")
        elif shape in ("cylinder", "capsule"):
            me = _make_unit_cylinder_mesh("_SHAR_UnitCylinder")
        else:
            me = _make_unit_box_mesh("_SHAR_UnitBox")

        vol = bpy.data.objects.new(f"{parent_col.name}_{shape}", me)
        vol.location = parent_col.location.copy()
        vol.scale = (2.0, 2.0, 2.0)
        vol.display_type = "WIRE"
        context.collection.objects.link(vol)
        vol.parent = parent_col
        vol.matrix_parent_inverse = parent_col.matrix_world.inverted()

        vso = vol.shar_object
        vso.shar_kind = "COLLISION_VOLUME"
        vso.vol_type = shape
        vso.vol_flat_end = (shape == "cylinder")
        _select_only(context, vol)
        return {"FINISHED"}


class SHAR_OT_add_intersection(Operator):
    bl_idname = "shar.add_intersection"
    bl_label = "Add Intersection"
    bl_description = "Create a SHAR Road Intersection node at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = bpy.data.objects.new("SHAR_Intersection", _make_unit_circle_mesh("_SHAR_UnitCircle"))
        obj.location = _cursor_loc(context)
        obj.scale = (10.0, 10.0, 1.0)
        obj.display_type = "WIRE"
        context.collection.objects.link(obj)
        so = obj.shar_object
        so.shar_kind = "INTERSECTION"
        so.p3d_name = obj.name
        so.intersection_radius = 10.0
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_add_fence(Operator):
    bl_idname = "shar.add_fence"
    bl_label = "Add Fence Wall"
    bl_description = "Create an editable SHAR Fence collision wall at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        me = bpy.data.meshes.new("SHAR_Fence")
        me.from_pydata([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 0.0, 4.0), (0.0, 0.0, 4.0)], [], [(0, 1, 2, 3)])
        me.update()
        obj = bpy.data.objects.new("SHAR_Fence", me)
        obj.location = _cursor_loc(context)
        obj.display_type = "WIRE"
        context.collection.objects.link(obj)
        so = obj.shar_object
        so.shar_kind = "FENCE"
        so.fence_kind = "fence_dsg"
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_add_pedpath(Operator):
    bl_idname = "shar.add_pedpath"
    bl_label = "Add Ped Path"
    bl_description = "Create an editable SHAR Pedestrian Path spline at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cd = bpy.data.curves.new("SHAR_PedPath", type="CURVE")
        cd.dimensions = "3D"
        sp = cd.splines.new("POLY")
        sp.points.add(2)
        sp.points[0].co = (0.0, 0.0, 0.0, 1.0)
        sp.points[1].co = (10.0, 0.0, 0.0, 1.0)
        sp.points[2].co = (20.0, 0.0, 0.0, 1.0)
        obj = bpy.data.objects.new("SHAR_PedPath", cd)
        obj.location = _cursor_loc(context)
        context.collection.objects.link(obj)
        obj.shar_object.shar_kind = "PEDPATH"
        _select_only(context, obj)
        return {"FINISHED"}


class SHAR_OT_sync_material_nodes(Operator):
    bl_idname = "shar.sync_material_nodes"
    bl_label = "Apply SHAR Flags to Material"
    bl_description = "Update Blender viewport material culling/alpha links from SHAR shader flags"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        mat = obj.active_material if obj else None
        if mat is None:
            self.report({"WARNING"}, "No active material")
            return {"CANCELLED"}
        sp = mat.shar_shader
        mat.use_backface_culling = not sp.two_sided
        if mat.use_nodes and mat.node_tree:
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            tex = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE"), None)
            if tex:
                tex.extension = "EXTEND" if sp.uv_mode == "1" else "REPEAT"
                if bsdf and (sp.translucent or sp.alpha_test or sp.blend_mode == "1"):
                    mat.node_tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# 3D Viewport N-Panel UI ("SHAR Tools")
# ---------------------------------------------------------------------------

class SHAR_PT_io_panel(Panel):
    bl_label = "SHAR P3D Import / Export"
    bl_idname = "SHAR_PT_io_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SHAR"

    def draw(self, context):
        layout = self.layout
        ss = context.scene.shar_scene

        row = layout.row(align=True)
        row.operator("shar.import_p3d", icon="IMPORT", text="Import .p3d")
        row.operator("shar.export_p3d", icon="EXPORT", text="Export .p3d")

        layout.operator("shar.inspect_p3d", icon="VIEWZOOM", text="Inspect .p3d Chunks")

        box = layout.box()
        box.label(text="Export Settings", icon="SETTINGS")
        box.prop(ss, "export_scope")
        box.prop(ss, "use_base_p3d")
        if ss.use_base_p3d:
            box.prop(ss, "source_p3d")

        sub = box.column(align=True)
        sub.label(text="Optional Pure3D Post-Process:")
        sub.prop(ss, "run_p3d2dsg")
        sub.prop(ss, "run_p3dgendsg")
        sub.prop(ss, "run_road_optimizer")


class SHAR_PT_map_tools_panel(Panel):
    bl_label = "SHAR Map Editor"
    bl_idname = "SHAR_PT_map_tools_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SHAR"

    def draw(self, context):
        layout = self.layout
        ss = context.scene.shar_scene

        box = layout.box()
        box.label(text="WorldBuilder Entities", icon="EMPTY_ARROWS")
        box.prop(ss, "add_locator_type", text="Type")
        box.operator("shar.add_locator", icon="ADD")

        row = box.row(align=True)
        op_box = row.operator("shar.add_trigger", text="Box Trigger", icon="CUBE")
        op_box.trigger_type = "1"
        op_sph = row.operator("shar.add_trigger", text="Sphere Trigger", icon="SPHERE")
        op_sph.trigger_type = "0"

        box.operator("shar.add_spline", icon="CURVE_PATH", text="Add Spline / Rail Cam")

        box2 = layout.box()
        box2.label(text="Collision & Navigation", icon="MESH_ICOSPHERE")
        box2.prop(ss, "add_collision_shape", text="Shape")
        box2.operator("shar.add_collision", icon="MOD_PHYSICS")

        row2 = box2.row(align=True)
        row2.operator("shar.add_intersection", icon="MESH_CIRCLE", text="Intersection")
        row2.operator("shar.add_fence", icon="MESH_PLANE", text="Fence")
        box2.operator("shar.add_pedpath", icon="OUTLINER_OB_CURVE", text="Add Ped Path")


class SHAR_PT_object_props_panel(Panel):
    bl_label = "SHAR Object Properties"
    bl_idname = "SHAR_PT_object_props_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SHAR"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        if obj is None:
            layout.label(text="Select an object to inspect.")
            return

        so = obj.shar_object
        layout.prop(so, "shar_kind")
        layout.prop(so, "p3d_name")

        if so.shar_kind == "MESH":
            layout.prop(so, "dsg_type")
            layout.prop(so, "wrapper_name")
            row = layout.row(align=True)
            row.prop(so, "cast_shadow")
            row.prop(so, "has_alpha")

        elif so.shar_kind == "COLLISION":
            layout.prop(so, "dsg_type")
            layout.prop(so, "wrapper_name")
            layout.prop(so, "col_static")
            layout.prop(so, "col_default_area")
            row = layout.row(align=True)
            row.prop(so, "col_can_spin")
            row.prop(so, "col_can_roll")
            row2 = layout.row(align=True)
            row2.prop(so, "col_can_slide")
            row2.prop(so, "col_can_bounce")

        elif so.shar_kind == "COLLISION_VOLUME":
            layout.prop(so, "vol_type")
            row = layout.row(align=True)
            row.prop(so, "vol_obj_ref_index")
            row.prop(so, "vol_owner_index")
            if so.vol_type in {"cylinder", "capsule"}:
                layout.prop(so, "vol_flat_end")

        elif so.shar_kind == "LOCATOR":
            layout.prop(so, "locator_type")
            layout.prop(so, "locator_data_str")
            layout.prop(so, "has_extra_matrix")

        elif so.shar_kind == "TRIGGER_VOLUME":
            layout.prop(so, "trigger_type")

        elif so.shar_kind == "SPLINE":
            layout.prop(so, "has_rail_cam")
            if so.has_rail_cam:
                box = layout.box()
                box.prop(so, "rail_name")
                box.prop(so, "rail_behaviour")
                box.prop(so, "rail_fov")
                row = box.row(align=True)
                row.prop(so, "rail_min_radius")
                row.prop(so, "rail_max_radius")
                row2 = box.row(align=True)
                row2.prop(so, "rail_position_lag")
                row2.prop(so, "rail_target_lag")

        elif so.shar_kind == "INTERSECTION":
            layout.prop(so, "intersection_type")
            layout.prop(so, "intersection_radius")

        elif so.shar_kind == "ROAD":
            layout.prop(so, "road_type")
            layout.prop(so, "road_start_intersection")
            layout.prop(so, "road_end_intersection")
            row = layout.row(align=True)
            row.prop(so, "road_density")
            row.prop(so, "road_speed")

        elif so.shar_kind == "ROAD_SEGMENT":
            layout.prop(so, "road_seg_data_name")

        elif so.shar_kind == "FENCE":
            layout.prop(so, "fence_kind")


class SHAR_PT_shader_props_panel(Panel):
    bl_label = "SHAR Pure3D Shader"
    bl_idname = "SHAR_PT_shader_props_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SHAR"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        mat = obj.active_material if obj else None
        if mat is None:
            layout.label(text="Active object has no material.")
            return

        sp = mat.shar_shader
        layout.prop(sp, "p3d_name")
        layout.prop(sp, "pddi_shader")
        layout.prop(sp, "diffuse_texture")
        layout.prop(sp, "texture_format")

        row = layout.row(align=True)
        row.prop(sp, "lit")
        row.prop(sp, "two_sided")
        row2 = layout.row(align=True)
        row2.prop(sp, "translucent")
        row2.prop(sp, "alpha_test")

        layout.prop(sp, "blend_mode")
        layout.prop(sp, "uv_mode")
        layout.operator("shar.sync_material_nodes", icon="FILE_REFRESH")


# ---------------------------------------------------------------------------
# File > Import / Export Menu Hooks
# ---------------------------------------------------------------------------

def _menu_func_import(self, context):
    self.layout.operator(SHAR_OT_import_p3d.bl_idname, text="Simpsons: Hit & Run (.p3d)")


def _menu_func_export(self, context):
    self.layout.operator(SHAR_OT_export_p3d.bl_idname, text="Simpsons: Hit & Run (.p3d)")


CLASSES = (
    SHAR_OT_import_p3d,
    SHAR_OT_export_p3d,
    SHAR_OT_inspect_p3d,
    SHAR_OT_add_locator,
    SHAR_OT_add_trigger,
    SHAR_OT_add_spline,
    SHAR_OT_add_collision,
    SHAR_OT_add_intersection,
    SHAR_OT_add_fence,
    SHAR_OT_add_pedpath,
    SHAR_OT_sync_material_nodes,
    SHAR_PT_io_panel,
    SHAR_PT_map_tools_panel,
    SHAR_PT_object_props_panel,
    SHAR_PT_shader_props_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)
    bpy.types.TOPBAR_MT_file_export.append(_menu_func_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_menu_func_export)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
