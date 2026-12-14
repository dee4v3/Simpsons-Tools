"""Importer for Simpsons: Hit & Run (.p3d) files via p3d_bridge.exe."""

import hashlib
import json
import math
import os
import struct
import tempfile

import bpy
import bmesh
from mathutils import Matrix, Vector

from .bridge import (
    p3d_to_bl_mat,
    p3d_to_bl_vec,
    sanitize_filename,
    unpack_p3d,
)


def _get_or_create_collection(name, parent=None):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        if parent is None:
            bpy.context.scene.collection.children.link(col)
        else:
            parent.children.link(col)
    return col


def _link_obj(obj, collection):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)


def _make_unit_box_mesh(name):
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)  # [-1, 1]^3 so scale == half-extents
    bm.to_mesh(me)
    bm.free()
    return me


def _make_unit_sphere_mesh(name):
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=10, radius=1.0)
    bm.to_mesh(me)
    bm.free()
    return me


def _make_unit_cylinder_mesh(name):
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=16,
        radius1=1.0,
        radius2=1.0,
        depth=2.0,  # [-1, 1] along Z
    )
    bm.to_mesh(me)
    bm.free()
    return me


def _make_unit_circle_mesh(name):
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=False, radius=1.0, segments=24)
    bm.to_mesh(me)
    bm.free()
    return me


def _make_unit_wall_mesh(name):
    me = bpy.data.meshes.get(name)
    if me is not None:
        return me
    me = bpy.data.meshes.new(name)
    verts = [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)]
    me.from_pydata(verts, [], [(0, 1, 2, 3)])
    me.update()
    return me


def _rotation_from_z_axis(axis_bl):
    v = Vector(axis_bl)
    if v.length < 1e-6:
        return Matrix.Identity(3)
    v.normalize()
    up = Vector((0.0, 0.0, 1.0))
    quat = up.rotation_difference(v)
    return quat.to_matrix()


def _create_material_from_shader(shd_json, tex_images):
    name = shd_json.get("name") or "SHAR_Shader"
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True

    sp = mat.shar_shader
    sp.p3d_name = name
    sp.pddi_shader = shd_json.get("pddi_shader", "simple")
    sp.translucent = bool(shd_json.get("translucent", False))
    sp.vertex_needs = int(shd_json.get("vertex_needs", 0))
    # Clamp unsigned 32-bit vertex_mask to signed int32 for Blender IntProperty
    vmask = int(shd_json.get("vertex_mask", 0xFFFFFFFF))
    if vmask >= 0x80000000:
        vmask -= 0x100000000
    sp.vertex_mask = vmask

    tex_params = shd_json.get("tex_params", {})
    int_params = shd_json.get("int_params", {})
    col_params = shd_json.get("colour_params", {})

    sp.raw_params_json = json.dumps({
        "tex_params": tex_params,
        "int_params": int_params,
        "float_params": shd_json.get("float_params", {}),
        "colour_params": col_params,
        "vector_params": shd_json.get("vector_params", {}),
    })

    tex_name = tex_params.get("TEX", "")
    sp.diffuse_texture = tex_name
    sp.lit = bool(int_params.get("LIT", 1))
    sp.two_sided = bool(int_params.get("2SID", 0))
    sp.alpha_test = bool(int_params.get("ATST", 0))
    bmd = str(int_params.get("BLMD", 0))
    sp.blend_mode = bmd if bmd in {"0", "1", "2", "3", "4"} else "0"
    uvmd = str(int_params.get("UVMD", 0))
    sp.uv_mode = uvmd if uvmd in {"0", "1"} else "0"

    # Build Blender 4.3 Principled BSDF node tree
    nt = mat.node_tree
    nt.nodes.clear()
    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (300, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (0, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    # Diffuse color
    diff = col_params.get("DIFF")
    if diff and len(diff) >= 4:
        bsdf.inputs["Base Color"].default_value = (
            float(diff[0]),
            float(diff[1]),
            float(diff[2]),
            1.0,
        )

    # Roughness / Specular sensible defaults for retro game art
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.75
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.25

    # Wire diffuse texture if extracted
    img = tex_images.get(tex_name) or tex_images.get(tex_name.lower())
    if img is not None:
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.location = (-320, 100)
        tex_node.image = img
        if sp.uv_mode == "1":
            tex_node.extension = "EXTEND"
        else:
            tex_node.extension = "REPEAT"
        nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
        if sp.translucent or sp.alpha_test or sp.blend_mode == "1":
            nt.links.new(tex_node.outputs["Alpha"], bsdf.inputs["Alpha"])

    mat.use_backface_culling = not sp.two_sided
    return mat


def _build_mesh_datablock(mesh_json, bin_data, mat_map):
    name = mesh_json.get("name") or "SHAR_Mesh"
    primgroups = mesh_json.get("primgroups", [])

    verts = []
    normals = []
    uv0_per_vert = []
    uv1_per_vert = []
    col_per_vert = []
    faces = []
    face_mat_indices = []
    materials = []
    mat_index_map = {}

    has_any_norm = False
    has_any_uv0 = False
    has_any_uv1 = False
    has_any_col = False

    seen_face_sets = set()

    for pg in primgroups:
        vcount = int(pg.get("vertex_count", 0))
        tcount = int(pg.get("tri_count", 0))
        if vcount <= 0 or tcount <= 0:
            continue

        shd_name = pg.get("shader", "")
        if shd_name:
            if shd_name not in mat_index_map:
                mat = mat_map.get(shd_name)
                if mat is None:
                    mat = bpy.data.materials.get(shd_name) or bpy.data.materials.new(shd_name)
                    mat.shar_shader.p3d_name = shd_name
                    mat_map[shd_name] = mat
                mat_index_map[shd_name] = len(materials)
                materials.append(mat)
            mat_idx = mat_index_map[shd_name]
        else:
            mat_idx = 0

        pos_off = int(pg.get("pos_offset", 0))
        idx_off = int(pg.get("idx_offset", 0))
        pos_floats = struct.unpack_from(f"<{vcount * 3}f", bin_data, pos_off)
        idx_ints = struct.unpack_from(f"<{tcount * 3}I", bin_data, idx_off)

        norm_floats = None
        if "norm_offset" in pg:
            norm_floats = struct.unpack_from(f"<{vcount * 3}f", bin_data, int(pg["norm_offset"]))
            has_any_norm = True

        uv0_floats = None
        if "uv0_offset" in pg:
            uv0_floats = struct.unpack_from(f"<{vcount * 2}f", bin_data, int(pg["uv0_offset"]))
            has_any_uv0 = True

        uv1_floats = None
        if "uv1_offset" in pg:
            uv1_floats = struct.unpack_from(f"<{vcount * 2}f", bin_data, int(pg["uv1_offset"]))
            has_any_uv1 = True

        col_floats = None
        if "col_offset" in pg:
            col_floats = struct.unpack_from(f"<{vcount * 4}f", bin_data, int(pg["col_offset"]))
            has_any_col = True

        base_v = len(verts)
        for i in range(vcount):
            px, py, pz = pos_floats[i * 3], pos_floats[i * 3 + 1], pos_floats[i * 3 + 2]
            verts.append((px, pz, py))
            if norm_floats is not None:
                nx, ny, nz = norm_floats[i * 3], norm_floats[i * 3 + 1], norm_floats[i * 3 + 2]
                v = Vector((nx, nz, ny))
                if v.length > 1e-6:
                    v.normalize()
                    normals.append((v.x, v.y, v.z))
                else:
                    normals.append((0.0, 0.0, 1.0))
            else:
                normals.append((0.0, 0.0, 1.0))

            if uv0_floats is not None:
                uv0_per_vert.append((uv0_floats[i * 2], uv0_floats[i * 2 + 1]))
            else:
                uv0_per_vert.append((0.0, 0.0))

            if uv1_floats is not None:
                uv1_per_vert.append((uv1_floats[i * 2], uv1_floats[i * 2 + 1]))
            else:
                uv1_per_vert.append((0.0, 0.0))

            if col_floats is not None:
                col_per_vert.append((
                    col_floats[i * 4],
                    col_floats[i * 4 + 1],
                    col_floats[i * 4 + 2],
                    col_floats[i * 4 + 3],
                ))
            else:
                col_per_vert.append((1.0, 1.0, 1.0, 1.0))

        for t in range(tcount):
            i0 = idx_ints[t * 3]
            i1 = idx_ints[t * 3 + 1]
            i2 = idx_ints[t * 3 + 2]
            if i0 >= vcount or i1 >= vcount or i2 >= vcount:
                continue
            if i0 == i1 or i1 == i2 or i0 == i2:
                continue
            # Reverse winding for LHS -> RHS mirror (swap Y/Z)
            a, b, c = base_v + i0, base_v + i2, base_v + i1
            fkey = frozenset((a, b, c))
            if fkey in seen_face_sets:
                # Duplicate vertices so two-sided or overlapping faces never fail Blender validation
                na = len(verts)
                for src in (a, b, c):
                    verts.append(verts[src])
                    normals.append(normals[src])
                    uv0_per_vert.append(uv0_per_vert[src])
                    uv1_per_vert.append(uv1_per_vert[src])
                    col_per_vert.append(col_per_vert[src])
                a, b, c = na, na + 1, na + 2
                seen_face_sets.add(frozenset((a, b, c)))
            else:
                seen_face_sets.add(fkey)
            faces.append((a, b, c))
            face_mat_indices.append(mat_idx)

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    for m in materials:
        me.materials.append(m)

    if faces and materials:
        me.polygons.foreach_set("material_index", face_mat_indices)

    n_loops = len(me.loops)
    if n_loops > 0:
        loop_vidxs = [0] * n_loops
        me.loops.foreach_get("vertex_index", loop_vidxs)

        if has_any_uv0:
            uv0 = me.uv_layers.new(name="UVMap")
            flat = [0.0] * (n_loops * 2)
            for li, vi in enumerate(loop_vidxs):
                u, v = uv0_per_vert[vi]
                flat[li * 2] = u
                flat[li * 2 + 1] = v
            uv0.data.foreach_set("uv", flat)

        if has_any_uv1:
            uv1 = me.uv_layers.new(name="UVMap1")
            flat = [0.0] * (n_loops * 2)
            for li, vi in enumerate(loop_vidxs):
                u, v = uv1_per_vert[vi]
                flat[li * 2] = u
                flat[li * 2 + 1] = v
            uv1.data.foreach_set("uv", flat)

        if has_any_col:
            ca = me.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
            flat = [1.0] * (n_loops * 4)
            for li, vi in enumerate(loop_vidxs):
                r, g, b, a_val = col_per_vert[vi]
                flat[li * 4] = r
                flat[li * 4 + 1] = g
                flat[li * 4 + 2] = b
                flat[li * 4 + 3] = a_val
            ca.data.foreach_set("color", flat)

    me.update()
    if has_any_norm and len(normals) == len(me.vertices) and faces:
        try:
            me.normals_split_custom_set_from_vertices(normals)
        except Exception:
            pass

    return me


def _import_collision_volume_node(vol_json, parent_obj, col_collection, prefix, idx_counter, joint_mats=None):
    vtype = vol_json.get("type", "bbox")
    idx_counter[0] += 1
    obj_name = f"{prefix}_{vtype}_{idx_counter[0]}"

    pos = p3d_to_bl_vec(vol_json.get("position", [0.0, 0.0, 0.0]))
    obj_ref = int(vol_json.get("obj_ref_index", 0))
    jmat = None
    if joint_mats and vtype != "bbox" and 0 <= obj_ref < len(joint_mats):
        jmat = joint_mats[obj_ref]

    if vtype == "obbox":
        obj = bpy.data.objects.new(obj_name, _make_unit_box_mesh("_SHAR_UnitBox"))
        axes = vol_json.get("axes", [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        lengths = vol_json.get("lengths", [1.0, 1.0, 1.0])
        b0 = p3d_to_bl_vec(axes[0]).normalized()
        b1 = p3d_to_bl_vec(axes[1]).normalized()
        b2 = p3d_to_bl_vec(axes[2]).normalized()
        rot = Matrix((
            (b0.x, b1.x, b2.x),
            (b0.y, b1.y, b2.y),
            (b0.z, b1.z, b2.z),
        ))
        if rot.determinant() < 0.0:
            # Flip third axis (symmetric box) to keep right-handed rotation + positive scale
            rot = Matrix((
                (b0.x, b1.x, -b2.x),
                (b0.y, b1.y, -b2.y),
                (b0.z, b1.z, -b2.z),
            ))
        mat = rot.to_4x4()
        mat.translation = pos
        scale_mat = Matrix.Diagonal((
            max(abs(float(lengths[0])), 1e-4),
            max(abs(float(lengths[1])), 1e-4),
            max(abs(float(lengths[2])), 1e-4),
            1.0,
        ))
        obj.matrix_basis = mat @ scale_mat
        obj.display_type = "WIRE"
    elif vtype == "sphere":
        obj = bpy.data.objects.new(obj_name, _make_unit_sphere_mesh("_SHAR_UnitSphere"))
        r = max(float(vol_json.get("radius", 1.0)), 1e-4)
        obj.location = pos
        obj.scale = (r, r, r)
        obj.display_type = "WIRE"
    elif vtype in ("cylinder", "capsule"):
        obj = bpy.data.objects.new(obj_name, _make_unit_cylinder_mesh("_SHAR_UnitCylinder"))
        r = max(float(vol_json.get("radius", 1.0)), 1e-4)
        hlen = max(float(vol_json.get("length", 1.0)), 1e-4)
        axis_bl = p3d_to_bl_vec(vol_json.get("axis", [0.0, 1.0, 0.0]))
        rot = _rotation_from_z_axis(axis_bl).to_4x4()
        rot.translation = pos
        obj.matrix_basis = rot @ Matrix.Diagonal((r, r, hlen, 1.0))
        obj.display_type = "WIRE"
    elif vtype == "wall":
        obj = bpy.data.objects.new(obj_name, _make_unit_wall_mesh("_SHAR_UnitWall"))
        n_bl = p3d_to_bl_vec(vol_json.get("normal", [0.0, 1.0, 0.0]))
        rot = _rotation_from_z_axis(n_bl).to_4x4()
        rot.translation = pos
        obj.matrix_basis = rot
        obj.display_type = "WIRE"
    else:
        obj = bpy.data.objects.new(obj_name, None)
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.5
        obj.location = pos

    if jmat is not None:
        local_m = obj.matrix_basis.copy()
        obj.matrix_basis = jmat @ local_m

    _link_obj(obj, col_collection)
    obj.parent = parent_obj

    so = obj.shar_object
    so.shar_kind = "COLLISION_VOLUME"
    so.vol_type = vtype if vtype in {"bbox", "obbox", "sphere", "cylinder", "capsule", "wall"} else "bbox"
    so.vol_obj_ref_index = obj_ref
    so.vol_owner_index = int(vol_json.get("owner_index", 0))
    so.vol_radius = float(vol_json.get("radius", 1.0))
    so.vol_half_length = float(vol_json.get("length", 1.0))
    so.vol_flat_end = bool(vol_json.get("flat_end", False))

    for child_v in vol_json.get("children", []):
        _import_collision_volume_node(child_v, obj, col_collection, prefix, idx_counter, joint_mats=joint_mats)

    return obj


def _create_spline_object(sp_json, collection, parent_obj=None):
    name = sp_json.get("name") or "SHAR_Spline"
    cvs = sp_json.get("cvs", [])
    curve_data = bpy.data.curves.new(name=name, type="CURVE")
    curve_data.dimensions = "3D"
    poly = curve_data.splines.new("POLY")
    if cvs:
        poly.points.add(max(0, len(cvs) - 1))
        for i, pt in enumerate(cvs):
            v = p3d_to_bl_vec(pt)
            poly.points[i].co = (v.x, v.y, v.z, 1.0)

    obj = bpy.data.objects.new(name, curve_data)
    _link_obj(obj, collection)
    if parent_obj is not None:
        obj.parent = parent_obj
        obj.matrix_parent_inverse = parent_obj.matrix_world.inverted()

    so = obj.shar_object
    so.shar_kind = "SPLINE"
    so.p3d_name = name
    rc = sp_json.get("rail_cam")
    if rc:
        so.has_rail_cam = True
        so.rail_name = rc.get("name", "")
        so.rail_behaviour = int(rc.get("behaviour", 0))
        so.rail_min_radius = float(rc.get("min_radius", 0.0))
        so.rail_max_radius = float(rc.get("max_radius", 1.0))
        so.rail_track_rail = int(rc.get("track_rail", 0))
        so.rail_track_dist = float(rc.get("track_dist", 0.0))
        so.rail_reverse_sense = int(rc.get("reverse_sense", 0))
        so.rail_fov = float(rc.get("fov", 70.0))
        to = rc.get("target_offset", [0.0, 0.0, 0.0])
        ap = rc.get("axis_play", [0.0, 0.0, 0.0])
        so.rail_target_offset = (float(to[0]), float(to[2]), float(to[1]))
        so.rail_axis_play = (float(ap[0]), float(ap[2]), float(ap[1]))
        so.rail_position_lag = float(rc.get("position_lag", 0.0))
        so.rail_target_lag = float(rc.get("target_lag", 0.0))
    return obj


def import_p3d(
    context,
    filepath,
    import_textures=True,
    import_meshes=True,
    import_collisions=True,
    import_locators=True,
    import_roads=True,
    import_fences=True,
    import_pedpaths=True,
    set_as_base=True,
):
    """Unpack and import a SHAR .p3d file into the active Blender scene."""
    p3d_abs = os.path.abspath(filepath)
    stem = sanitize_filename(os.path.splitext(os.path.basename(p3d_abs))[0])
    path_hash = hashlib.md5(p3d_abs.encode("utf-8")).hexdigest()[:8]
    cache_dir = os.path.join(tempfile.gettempdir(), "blender_shar_cache", f"{stem}_{path_hash}")

    summary_msg = unpack_p3d(p3d_abs, cache_dir, no_textures=(not import_textures))

    scene_json_path = os.path.join(cache_dir, "scene.json")
    with open(scene_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    bin_path = os.path.join(cache_dir, data.get("geometry_bin", "geometry.bin"))
    bin_data = b""
    if os.path.isfile(bin_path):
        with open(bin_path, "rb") as f:
            bin_data = f.read()

    if set_as_base:
        context.scene.shar_scene.source_p3d = p3d_abs
        context.scene.shar_scene.use_base_p3d = True

    if data.get("road_segment_data"):
        context.scene.shar_scene.road_segment_data_json = json.dumps(data["road_segment_data"])

    root_col = _get_or_create_collection(f"SHAR_{stem}")

    # 1. Load extracted PNG textures
    tex_images = {}
    tex_formats = {}
    if import_textures:
        for tex in data.get("textures", []):
            tname = tex.get("name", "")
            rel = tex.get("png") or tex.get("png_file") or ""
            if not rel:
                continue
            full_png = os.path.join(cache_dir, rel)
            if os.path.isfile(full_png):
                img = bpy.data.images.load(full_png, check_existing=True)
                img.name = tname or os.path.basename(full_png)
                tex_images[tname] = img
                tex_images[tname.lower()] = img
                fmt = tex.get("format", "PNG")
                if fmt in {"PNG", "DXT1", "DXT3", "DXT5"}:
                    tex_formats[tname] = fmt
                    tex_formats[tname.lower()] = fmt

    # 2. Create Materials from Shaders
    mat_map = {}
    for shd in data.get("shaders", []):
        mat = _create_material_from_shader(shd, tex_images)
        tname = mat.shar_shader.diffuse_texture
        if tname in tex_formats:
            mat.shar_shader.texture_format = tex_formats[tname]
        elif tname.lower() in tex_formats:
            mat.shar_shader.texture_format = tex_formats[tname.lower()]
        mat_map[shd.get("name", mat.name)] = mat

    counts = {
        "meshes": 0,
        "collisions": 0,
        "locators": 0,
        "intersections": 0,
        "roads": 0,
        "fences": 0,
        "pedpaths": 0,
    }

    # 3. Import Meshes
    if import_meshes and data.get("meshes"):
        mesh_col = _get_or_create_collection(f"{stem}_Meshes", root_col)
        intersect_col = None
        for mj in data["meshes"]:
            me = _build_mesh_datablock(mj, bin_data, mat_map)
            dsg_type = mj.get("dsg_type", "mesh")
            mname = mj.get("name", "SHAR_Mesh")
            wname = mj.get("wrapper_name", "")
            instances = mj.get("instances", [])

            target_col = mesh_col
            if dsg_type == "intersect_dsg":
                if intersect_col is None:
                    intersect_col = _get_or_create_collection(f"{stem}_TerrainIntersect", root_col)
                target_col = intersect_col

            if instances:
                for idx, imat in enumerate(instances):
                    obj = bpy.data.objects.new(f"{mname}" if idx == 0 else f"{mname}_inst{idx}", me)
                    obj.matrix_world = p3d_to_bl_mat(imat)
                    _link_obj(obj, target_col)
                    so = obj.shar_object
                    so.shar_kind = "MESH" if idx == 0 else "IGNORE"
                    so.p3d_name = mname
                    so.wrapper_name = wname
                    valid_dsg = {t.identifier for t in obj.shar_object.bl_rna.properties["dsg_type"].enum_items}
                    so.dsg_type = dsg_type if dsg_type in valid_dsg else "mesh"
                    so.cast_shadow = bool(mj.get("cast_shadow", False))
                    so.has_alpha = bool(mj.get("has_alpha", False))
            else:
                obj = bpy.data.objects.new(mname, me)
                _link_obj(obj, target_col)
                so = obj.shar_object
                so.shar_kind = "MESH"
                so.p3d_name = mname
                so.wrapper_name = wname
                valid_dsg = {t.identifier for t in obj.shar_object.bl_rna.properties["dsg_type"].enum_items}
                so.dsg_type = dsg_type if dsg_type in valid_dsg else "mesh"
                so.cast_shadow = bool(mj.get("cast_shadow", False))
                so.has_alpha = bool(mj.get("has_alpha", False))
                if dsg_type == "intersect_dsg":
                    obj.display_type = "WIRE"

            counts["meshes"] += 1

    # Build skeleton joint world matrices for collision/composite assembly
    skel_joint_mats = {}
    skel_joint_raw = {}
    for skel in data.get("skeletons", []):
        sname = skel.get("name", "")
        if not sname:
            continue
        joints = skel.get("joints", [])
        skel_joint_mats[sname] = [p3d_to_bl_mat(j.get("world_matrix")) for j in joints]
        skel_joint_raw[sname] = [j.get("world_matrix") for j in joints]

    # 4. Import Collisions
    if import_collisions and data.get("collisions"):
        col_col = _get_or_create_collection(f"{stem}_Collisions", root_col)
        for cj in data["collisions"]:
            cname = cj.get("name") or "SHAR_Collision"
            parent_empty = bpy.data.objects.new(f"COL_{cname}", None)
            parent_empty.empty_display_type = "PLAIN_AXES"
            parent_empty.empty_display_size = 0.5
            instances = cj.get("instances", [])
            if instances:
                parent_empty.matrix_world = p3d_to_bl_mat(instances[0])
            _link_obj(parent_empty, col_col)

            so = parent_empty.shar_object
            so.shar_kind = "COLLISION"
            so.p3d_name = cname
            so.wrapper_name = cj.get("wrapper_name", "")
            dsg_type = cj.get("dsg_type", "collision")
            valid_dsg = {t.identifier for t in so.bl_rna.properties["dsg_type"].enum_items}
            so.dsg_type = dsg_type if dsg_type in valid_dsg else "collision"
            so.col_static = bool(cj.get("static", True))
            so.col_default_area = int(cj.get("default_area", 0))
            so.col_can_spin = bool(cj.get("can_spin", False))
            so.col_can_roll = bool(cj.get("can_roll", False))
            so.col_can_slide = bool(cj.get("can_slide", False))
            so.col_can_bounce = bool(cj.get("can_bounce", False))
            so.col_string_data = cj.get("string_data", "NoData")
            so.col_num_sub_object = int(cj.get("num_sub_object", 0))
            skel_name = cj.get("skeleton", "")
            joint_mats = skel_joint_mats.get(skel_name) if skel_name else None
            meta = {}
            if "owners" in cj:
                meta["owners"] = cj["owners"]
            if "self_collisions" in cj:
                meta["self_collisions"] = cj["self_collisions"]
            if skel_name and skel_name in skel_joint_raw:
                meta["joint_world_mats"] = skel_joint_raw[skel_name]
            so.col_raw_meta_json = json.dumps(meta) if meta else ""

            if "volume" in cj:
                _import_collision_volume_node(cj["volume"], parent_empty, col_col, cname, [0], joint_mats=joint_mats)

            counts["collisions"] += 1

    # 5. Import Locators, Trigger Volumes, and Splines
    if import_locators and (data.get("locators") or data.get("splines")):
        loc_col = _get_or_create_collection(f"{stem}_Locators", root_col)
        for lj in data.get("locators", []):
            lname = lj.get("name") or "SHAR_Locator"
            loc_obj = bpy.data.objects.new(lname, None)
            loc_obj.empty_display_type = "ARROWS"
            loc_obj.empty_display_size = 1.5
            if "extra_matrix" in lj:
                mat = p3d_to_bl_mat(lj["extra_matrix"])
                mat.translation = p3d_to_bl_vec(lj.get("position", [0.0, 0.0, 0.0]))
                loc_obj.matrix_world = mat
            else:
                loc_obj.location = p3d_to_bl_vec(lj.get("position", [0.0, 0.0, 0.0]))
            _link_obj(loc_obj, loc_col)

            so = loc_obj.shar_object
            so.shar_kind = "LOCATOR"
            so.p3d_name = lname
            ltype_str = str(int(lj.get("locator_type", 0)))
            valid_lt = {t.identifier for t in so.bl_rna.properties["locator_type"].enum_items}
            so.locator_type = ltype_str if ltype_str in valid_lt else "0"
            so.locator_data_str = ", ".join(str(int(x)) for x in lj.get("data_elements", []))
            so.has_extra_matrix = "extra_matrix" in lj

            # Triggers
            for tj in lj.get("triggers", []):
                tname = tj.get("name") or f"{lname}_Trigger"
                ttype = int(tj.get("trigger_type", 1))
                mesh = _make_unit_sphere_mesh("_SHAR_UnitSphere") if ttype == 0 else _make_unit_box_mesh("_SHAR_UnitBox")
                t_obj = bpy.data.objects.new(tname, mesh)
                t_mat = p3d_to_bl_mat(tj.get("matrix"))
                sc = tj.get("scale", [1.0, 1.0, 1.0])
                scale_mat = Matrix.Diagonal((
                    max(abs(float(sc[0])), 1e-4),
                    max(abs(float(sc[2])), 1e-4),
                    max(abs(float(sc[1])), 1e-4),
                    1.0,
                ))
                t_obj.matrix_world = t_mat @ scale_mat
                t_obj.display_type = "WIRE"
                _link_obj(t_obj, loc_col)
                t_obj.parent = loc_obj
                t_obj.matrix_parent_inverse = loc_obj.matrix_world.inverted()

                tso = t_obj.shar_object
                tso.shar_kind = "TRIGGER_VOLUME"
                tso.p3d_name = tname
                tso.trigger_type = "0" if ttype == 0 else "1"

            # Child splines
            for sj in lj.get("splines", []):
                _create_spline_object(sj, loc_col, loc_obj)

            counts["locators"] += 1

        # Top-level splines
        for sj in data.get("splines", []):
            _create_spline_object(sj, loc_col, None)

    # 6. Import Intersections & Roads
    if import_roads and (data.get("intersections") or data.get("roads")):
        if data.get("intersections"):
            int_col = _get_or_create_collection(f"{stem}_Intersections", root_col)
            for ij in data["intersections"]:
                iname = ij.get("name") or "SHAR_Intersection"
                r = max(float(ij.get("radius", 10.0)), 0.1)
                obj = bpy.data.objects.new(iname, _make_unit_circle_mesh("_SHAR_UnitCircle"))
                obj.location = p3d_to_bl_vec(ij.get("centre", [0.0, 0.0, 0.0]))
                obj.scale = (r, r, 1.0)
                obj.display_type = "WIRE"
                _link_obj(obj, int_col)
                so = obj.shar_object
                so.shar_kind = "INTERSECTION"
                so.p3d_name = iname
                so.intersection_radius = r
                itype_str = str(int(ij.get("intersection_type", 0)))
                valid_it = {t.identifier for t in so.bl_rna.properties["intersection_type"].enum_items}
                so.intersection_type = itype_str if itype_str in valid_it else "0"
                counts["intersections"] += 1

        if data.get("roads"):
            road_col = _get_or_create_collection(f"{stem}_Roads", root_col)
            for rj in data["roads"]:
                rname = rj.get("name") or "SHAR_Road"
                segs = rj.get("segments", [])
                road_obj = bpy.data.objects.new(rname, None)
                road_obj.empty_display_type = "PLAIN_AXES"
                road_obj.empty_display_size = 1.0
                if segs:
                    first_mat = p3d_to_bl_mat(segs[0].get("hierarchy_matrix"))
                    road_obj.location = first_mat.translation
                _link_obj(road_obj, road_col)

                rso = road_obj.shar_object
                rso.shar_kind = "ROAD"
                rso.p3d_name = rname
                rso.road_type = int(rj.get("road_type", 0))
                rso.road_start_intersection = rj.get("start_intersection", "")
                rso.road_end_intersection = rj.get("end_intersection", "")
                rso.road_density = int(rj.get("density", 5))
                rso.road_speed = int(rj.get("speed", 50))

                pts_preview = []
                for sj in segs:
                    sname = sj.get("name") or f"{rname}_seg"
                    seg_obj = bpy.data.objects.new(sname, None)
                    seg_obj.empty_display_type = "SINGLE_ARROW"
                    seg_obj.empty_display_size = 2.0
                    smat = p3d_to_bl_mat(sj.get("hierarchy_matrix"))
                    seg_obj.matrix_world = smat
                    pts_preview.append(smat.translation.copy())
                    _link_obj(seg_obj, road_col)
                    seg_obj.parent = road_obj
                    seg_obj.matrix_parent_inverse = road_obj.matrix_world.inverted()

                    sso = seg_obj.shar_object
                    sso.shar_kind = "ROAD_SEGMENT"
                    sso.p3d_name = sname
                    sso.road_seg_data_name = sj.get("data_name", sname)
                    sso.road_seg_scale_matrix_json = json.dumps(sj.get("scale_matrix", []))

                if len(pts_preview) >= 2:
                    cd = bpy.data.curves.new(f"{rname}_Preview", type="CURVE")
                    cd.dimensions = "3D"
                    sp = cd.splines.new("POLY")
                    sp.points.add(len(pts_preview) - 1)
                    for i, pt in enumerate(pts_preview):
                        sp.points[i].co = (pt.x, pt.y, pt.z, 1.0)
                    p_obj = bpy.data.objects.new(f"{rname}_Preview", cd)
                    _link_obj(p_obj, road_col)
                    p_obj.parent = road_obj
                    p_obj.matrix_parent_inverse = road_obj.matrix_world.inverted()
                    p_obj.shar_object.shar_kind = "IGNORE"

                counts["roads"] += 1

    # 7. Import Fences
    if import_fences and data.get("fences"):
        fence_col = _get_or_create_collection(f"{stem}_Fences", root_col)
        for idx, fj in enumerate(data["fences"]):
            p0 = p3d_to_bl_vec(fj.get("start", [0.0, 0.0, 0.0]))
            p1 = p3d_to_bl_vec(fj.get("end", [1.0, 0.0, 0.0]))
            height = 4.0
            me = bpy.data.meshes.new(f"Fence_{idx}")
            # Local coords relative to p0 so object location sits at p0
            d = p1 - p0
            verts = [
                (0.0, 0.0, 0.0),
                (d.x, d.y, d.z),
                (d.x, d.y, d.z + height),
                (0.0, 0.0, height),
            ]
            me.from_pydata(verts, [], [(0, 1, 2, 3)])
            me.update()
            obj = bpy.data.objects.new(f"Fence_{idx}", me)
            obj.location = p0
            obj.display_type = "WIRE"
            _link_obj(obj, fence_col)
            so = obj.shar_object
            so.shar_kind = "FENCE"
            fkind = fj.get("kind", "fence_dsg")
            so.fence_kind = fkind if fkind in {"fence_dsg", "fenceline", "wall"} else "fence_dsg"
            counts["fences"] += 1

    # 8. Import PedPaths
    if import_pedpaths and data.get("pedpaths"):
        ped_col = _get_or_create_collection(f"{stem}_PedPaths", root_col)
        for idx, pj in enumerate(data["pedpaths"]):
            pts = pj.get("points", [])
            if len(pts) < 2:
                continue
            cd = bpy.data.curves.new(f"PedPath_{idx}", type="CURVE")
            cd.dimensions = "3D"
            sp = cd.splines.new("POLY")
            sp.points.add(len(pts) - 1)
            for i, pt in enumerate(pts):
                v = p3d_to_bl_vec(pt)
                sp.points[i].co = (v.x, v.y, v.z, 1.0)
            obj = bpy.data.objects.new(f"PedPath_{idx}", cd)
            _link_obj(obj, ped_col)
            obj.shar_object.shar_kind = "PEDPATH"
            counts["pedpaths"] += 1

    return counts, summary_msg
