"""Custom Blender PropertyGroups for SHAR Pure3D assets, shaders, and map entities."""

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup


SHAR_OBJECT_KINDS = [
    ("MESH", "Mesh / Geometry", "Pure3D mesh or DSG drawable"),
    ("COLLISION", "Collision Object", "Pure3D tlCollisionObject container"),
    ("COLLISION_VOLUME", "Collision Volume", "Child volume (OBBox, Sphere, Cylinder, Capsule, Wall)"),
    ("LOCATOR", "WB Locator", "SHAR WorldBuilder Locator (tlWBLocatorChunk)"),
    ("TRIGGER_VOLUME", "Trigger Volume", "Trigger volume child of a WB Locator"),
    ("SPLINE", "Spline / Rail Cam", "SHAR Spline (optionally with Rail Cam data)"),
    ("INTERSECTION", "Road Intersection", "SHAR Road Intersection node"),
    ("ROAD", "Road", "SHAR Road parent container"),
    ("ROAD_SEGMENT", "Road Segment", "Individual segment belonging to a SHAR Road"),
    ("FENCE", "Fence / Wall", "SHAR Fence collision wall (tlFenceDSGChunk / tlWallChunk)"),
    ("PEDPATH", "Pedestrian Path", "SHAR Pedestrian path spline (tlPedpathChunk)"),
    ("IGNORE", "Ignore on Export", "Helper/reference object excluded from P3D export"),
]

DSG_TYPES = [
    ("mesh", "Plain Mesh (tlMeshChunk)", "Standard Pure3D mesh (cars, characters, props)"),
    ("entity_dsg", "Entity DSG", "Static world visual mesh (tlEntityDSGChunk)"),
    ("intersect_dsg", "Intersect DSG", "Terrain ground collision triangles (tlIntersectDSGChunk)"),
    ("static_phys_dsg", "Static Phys DSG", "Static world collision wrapper (tlStaticPhysDSGChunk)"),
    ("dyna_phys_dsg", "Dyna Phys DSG", "Dynamic physics prop wrapper (tlDynaPhysDSGChunk)"),
    ("insta_entity_dsg", "Instanced Entity DSG", "Instanced static world mesh"),
    ("insta_static_phys_dsg", "Instanced Static Phys DSG", "Instanced static collider"),
    ("anim_coll_dsg", "Anim Coll DSG", "Animated collision DSG"),
    ("anim_dsg", "Anim DSG", "Animated visual DSG"),
    ("world_sphere_dsg", "World Sphere DSG", "Sky / world sphere DSG"),
    ("collision", "Plain Collision (tlCollisionObject)", "Standalone collision object (cars/characters)"),
]

COLLISION_VOLUME_TYPES = [
    ("bbox", "BBox (Group)", "Bounding box group container"),
    ("obbox", "OBBox", "Oriented bounding box"),
    ("sphere", "Sphere", "Collision sphere"),
    ("cylinder", "Cylinder", "Collision cylinder"),
    ("capsule", "Capsule", "Collision capsule"),
    ("wall", "Wall", "Collision plane/wall"),
]

LOCATOR_TYPES = [
    ("0", "0 - Event", "Event locator (cameras, missions, triggers)"),
    ("1", "1 - Script", "Script locator"),
    ("2", "2 - Generic", "Generic locator"),
    ("3", "3 - Car Start", "Player / AI car spawn point"),
    ("4", "4 - Spline", "Camera / path spline locator"),
    ("5", "5 - Dynamic Zone", "Dynamic zone streaming trigger"),
    ("6", "6 - Occlusion", "Occlusion locator"),
    ("7", "7 - Interior Entrance", "Interior entrance / exit locator"),
    ("8", "8 - Directional", "Directional locator"),
    ("9", "9 - Action", "Interactive action button locator"),
    ("10", "10 - FOV", "Field-of-view override locator"),
    ("11", "11 - Breakable Camera", "Breakable camera locator"),
    ("12", "12 - Static Camera", "Static camera locator"),
    ("13", "13 - Ped Group", "Pedestrian group zone locator"),
    ("14", "14 - Coin", "Collectible coin / gag spawn"),
]

TRIGGER_TYPES = [
    ("0", "Sphere", "Spherical trigger volume"),
    ("1", "Box (Rectangle)", "Oriented box trigger volume"),
]

INTERSECTION_TYPES = [
    ("0", "0 - Normal", "Standard intersection"),
    ("1", "1 - No Stop", "No stop sign"),
    ("2", "2 - N-Way", "N-Way stop"),
    ("3", "3 - No Stop (Free Flow)", "Free flow / highway junction"),
]

FENCE_KINDS = [
    ("fence_dsg", "Fence DSG", "Runtime map fence (tlFenceDSGChunk)"),
    ("fenceline", "Fence Line", "Source fenceline (tlFenceLineChunk)"),
    ("wall", "Raw Wall", "Standalone tlWallChunk"),
]

BLEND_MODES = [
    ("0", "None (Opaque)", "PDDI_BLEND_NONE"),
    ("1", "Alpha", "PDDI_BLEND_ALPHA"),
    ("2", "Additive", "PDDI_BLEND_ADD"),
    ("3", "Subtractive", "PDDI_BLEND_SUBTRACT"),
    ("4", "Modulate", "PDDI_BLEND_MODULATE"),
]

UV_MODES = [
    ("0", "Tile (Wrap)", "PDDI_UV_TILE"),
    ("1", "Clamp", "PDDI_UV_CLAMP"),
]

TEXTURE_FORMATS = [
    ("PNG", "PNG (Uncompressed)", "Store texture as PNG image data inside P3D"),
    ("DXT1", "DXT1 (Opaque / 1-bit Alpha)", "Compress texture to DXT1 via toollib s3tc"),
    ("DXT3", "DXT3 (Explicit Alpha)", "Compress texture to DXT3 via toollib s3tc"),
    ("DXT5", "DXT5 (Smooth Alpha)", "Compress texture to DXT5 via toollib s3tc"),
]


class SHARSceneProps(PropertyGroup):
    source_p3d: StringProperty(
        name="Base P3D",
        description="Original .p3d file used in Patch Mode (--base) to preserve skeletons, animations, particles, and untouched chunks",
        subtype="FILE_PATH",
        default="",
    )
    use_base_p3d: BoolProperty(
        name="Patch Original P3D (--base)",
        description="Preserve untouched chunks (skeletons, animations, physics, DSG wrappers) from Base P3D and patch only exported items",
        default=True,
    )
    export_scope: EnumProperty(
        name="Export Scope",
        items=[
            ("SCENE", "Entire Scene", "Export all SHAR-tagged objects in the scene"),
            ("SELECTED", "Selected Objects", "Export only selected objects (and their children)"),
            ("ACTIVE_COLLECTION", "Active Collection", "Export objects in the active collection"),
        ],
        default="SCENE",
    )
    run_p3d2dsg: BoolProperty(
        name="Run p3d2dsg",
        description="Post-process exported P3D with p3d2dsg.exe",
        default=False,
    )
    run_p3dgendsg: BoolProperty(
        name="Run p3dgendsg",
        description="Generate spatial DSG tree with p3dgendsg.exe",
        default=False,
    )
    run_road_optimizer: BoolProperty(
        name="Run roadOptimizer",
        description="Optimize road segments with roadOptimizer.exe",
        default=False,
    )
    road_segment_data_json: StringProperty(
        name="Road Segment Data JSON",
        description="Preserved tlRoadSegmentDataChunk table for lossless road export",
        default="[]",
    )
    add_locator_type: EnumProperty(
        name="New Locator Type",
        items=LOCATOR_TYPES,
        default="0",
    )
    add_collision_shape: EnumProperty(
        name="New Collision Shape",
        items=[
            ("obbox", "OBBox", "Oriented box collision volume"),
            ("sphere", "Sphere", "Spherical collision volume"),
            ("capsule", "Capsule", "Capsule collision volume"),
            ("cylinder", "Cylinder", "Cylinder collision volume"),
        ],
        default="obbox",
    )


class SHARShaderProps(PropertyGroup):
    p3d_name: StringProperty(
        name="Shader Chunk Name",
        description="Exact Pure3D tlShaderChunk name (defaults to Blender material name if blank)",
        default="",
    )
    pddi_shader: StringProperty(
        name="PDDI Shader",
        description="Pure3D shader type (e.g. simple, environment, layered, specular, error)",
        default="simple",
    )
    diffuse_texture: StringProperty(
        name="Diffuse Texture Name",
        description="Pure3D tlTextureChunk name referenced by TEX param (e.g. Simpson_house_A.bmp)",
        default="",
    )
    texture_format: EnumProperty(
        name="Export Format",
        items=TEXTURE_FORMATS,
        default="PNG",
    )
    translucent: BoolProperty(name="Translucent", default=False)
    lit: BoolProperty(name="Lit", default=True)
    two_sided: BoolProperty(name="Two-Sided", default=False)
    alpha_test: BoolProperty(name="Alpha Test", default=False)
    blend_mode: EnumProperty(name="Blend Mode", items=BLEND_MODES, default="0")
    uv_mode: EnumProperty(name="UV Mode", items=UV_MODES, default="0")
    vertex_needs: IntProperty(name="Vertex Needs", default=0)
    vertex_mask: IntProperty(name="Vertex Mask", default=-1)
    raw_params_json: StringProperty(
        name="Raw Pure3D Params JSON",
        description="Original FourCC shader parameters preserved for lossless round-trip",
        default="",
    )


class SHARObjectProps(PropertyGroup):
    shar_kind: EnumProperty(
        name="SHAR Type",
        items=SHAR_OBJECT_KINDS,
        default="MESH",
    )
    p3d_name: StringProperty(
        name="P3D Name",
        description="Exact Pure3D chunk name (prevents Blender .001 suffixes from breaking game references)",
        default="",
    )
    wrapper_name: StringProperty(
        name="DSG Wrapper Name",
        description="Parent DSG wrapper chunk name (if any)",
        default="",
    )
    dsg_type: EnumProperty(
        name="DSG Wrapper",
        items=DSG_TYPES,
        default="mesh",
    )
    cast_shadow: BoolProperty(name="Cast Shadow", default=False)
    has_alpha: BoolProperty(name="Has Alpha", default=False)

    # Collision object fields
    col_static: BoolProperty(name="Static Collision", default=True)
    col_default_area: IntProperty(name="Default Area", default=0, min=0)
    col_can_spin: BoolProperty(name="Can Spin", default=False)
    col_can_roll: BoolProperty(name="Can Roll", default=False)
    col_can_slide: BoolProperty(name="Can Slide", default=False)
    col_can_bounce: BoolProperty(name="Can Bounce", default=False)
    col_string_data: StringProperty(name="String Data", default="NoData")
    col_num_sub_object: IntProperty(name="Num Sub Objects", default=0, min=0)
    col_raw_meta_json: StringProperty(name="Collision Owners/SelfCol JSON", default="")

    # Collision volume fields
    vol_type: EnumProperty(name="Volume Shape", items=COLLISION_VOLUME_TYPES, default="obbox")
    vol_obj_ref_index: IntProperty(name="Obj Ref Index", default=0)
    vol_owner_index: IntProperty(name="Owner Index", default=0)
    vol_radius: FloatProperty(name="Radius", default=1.0, min=0.001)
    vol_half_length: FloatProperty(name="Half Length", default=1.0, min=0.0)
    vol_flat_end: BoolProperty(name="Flat End", default=False)

    # Locator fields
    locator_type: EnumProperty(name="Locator Type", items=LOCATOR_TYPES, default="0")
    locator_data_str: StringProperty(
        name="Data Elements",
        description="Comma-separated unsigned integers for tlWBLocatorChunk data elements",
        default="",
    )
    has_extra_matrix: BoolProperty(name="Export Extra Matrix", default=False)

    # Trigger volume fields
    trigger_type: EnumProperty(name="Trigger Shape", items=TRIGGER_TYPES, default="1")

    # Spline / RailCam fields
    has_rail_cam: BoolProperty(name="Has Rail Camera", default=False)
    rail_name: StringProperty(name="Rail Name", default="")
    rail_behaviour: IntProperty(name="Behaviour", default=0, min=0)
    rail_min_radius: FloatProperty(name="Min Radius", default=0.0)
    rail_max_radius: FloatProperty(name="Max Radius", default=1.0)
    rail_track_rail: IntProperty(name="Track Rail", default=0, min=0)
    rail_track_dist: FloatProperty(name="Track Dist", default=0.0)
    rail_reverse_sense: IntProperty(name="Reverse Sense", default=0, min=0)
    rail_fov: FloatProperty(name="FOV", default=70.0)
    rail_target_offset: FloatVectorProperty(name="Target Offset", size=3, default=(0.0, 0.0, 0.0))
    rail_axis_play: FloatVectorProperty(name="Axis Play", size=3, default=(0.0, 0.0, 0.0))
    rail_position_lag: FloatProperty(name="Position Lag", default=0.0)
    rail_target_lag: FloatProperty(name="Target Lag", default=0.0)

    # Intersection fields
    intersection_radius: FloatProperty(name="Radius", default=10.0, min=0.1)
    intersection_type: EnumProperty(name="Intersection Type", items=INTERSECTION_TYPES, default="0")

    # Road / Road Segment fields
    road_type: IntProperty(name="Road Type", default=0, min=0)
    road_start_intersection: StringProperty(name="Start Intersection", default="")
    road_end_intersection: StringProperty(name="End Intersection", default="")
    road_density: IntProperty(name="Traffic Density", default=5, min=0)
    road_speed: IntProperty(name="Speed Limit", default=50, min=0)
    road_seg_data_name: StringProperty(name="Segment Data Name", default="")
    road_seg_scale_matrix_json: StringProperty(name="Segment Scale Matrix JSON", default="")

    # Fence fields
    fence_kind: EnumProperty(name="Fence Kind", items=FENCE_KINDS, default="fence_dsg")


CLASSES = (
    SHARSceneProps,
    SHARShaderProps,
    SHARObjectProps,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.shar_scene = bpy.props.PointerProperty(type=SHARSceneProps)
    bpy.types.Material.shar_shader = bpy.props.PointerProperty(type=SHARShaderProps)
    bpy.types.Object.shar_object = bpy.props.PointerProperty(type=SHARObjectProps)


def unregister():
    del bpy.types.Object.shar_object
    del bpy.types.Material.shar_shader
    del bpy.types.Scene.shar_scene
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
