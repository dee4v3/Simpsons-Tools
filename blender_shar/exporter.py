"""Exporter from Blender 4.3+ scenes back to SHAR Pure3D (.p3d) via p3d_bridge.exe."""

import json
import os
import shutil
import struct
import tempfile

import bpy
from mathutils import Matrix, Vector

from .bridge import (
    bl_to_p3d_mat,
    bl_to_p3d_vec,
    p3d_to_bl_mat,
    pack_p3d,
    run_cli_tool,
    sanitize_filename,
)


class _BinWriter:
    def __init__(self):
        self.buf = bytearray()

    def append_floats(self, vals):
        off = len(self.buf)
        self.buf.extend(struct.pack(f"<{len(vals)}f", *vals))
        return off

    def append_uint32s(self, vals):
        off = len(self.buf)
        self.buf.extend(struct.pack(f"<{len(vals)}I", *vals))
        return off


def _collect_export_objects(context, scope):
    if scope == "SELECTED":
        objs = set(context.selected_objects)
        # Include descendants of selected parents (e.g. collision volumes, triggers, road segments)
        stack = list(objs)
        while stack:
            cur = stack.pop()
            for ch in cur.children:
                if ch not in objs:
                    objs.add(ch)
                    stack.append(ch)
        return list(objs)
    if scope == "ACTIVE_COLLECTION":
        col = context.collection
        if col is not None:
            return list(col.all_objects)
    return list(context.scene.objects)


def _find_material_image(mat):
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
    return None


def _save_image_to_png(img, dst_path):
    """Save a Blender image datablock to PNG on disk without altering scene state."""
    if img.filepath_raw and not img.packed_file:
        src = bpy.path.abspath(img.filepath_raw)
        if os.path.isfile(src) and src.lower().endswith(".png"):
            shutil.copyfile(src, dst_path)
            return True
    try:
        old_format = img.file_format
        img.filepath_raw = dst_path
        img.file_format = "PNG"
        img.save()
        img.file_format = old_format
        return os.path.isfile(dst_path)
    except Exception:
        return False


def _serialize_material(mat, staging_dir, exported_textures, exported_shaders):
    sp = mat.shar_shader
    shd_name = sp.p3d_name.strip() or mat.name
    if shd_name in exported_shaders:
        return shd_name

    # Start with raw original params if present so untouched FourCC params survive
    raw = {}
    if sp.raw_params_json:
        try:
            raw = json.loads(sp.raw_params_json)
        except Exception:
            raw = {}

    tex_params = dict(raw.get("tex_params", {}))
    int_params = dict(raw.get("int_params", {}))
    float_params = dict(raw.get("float_params", {}))
    col_params = dict(raw.get("colour_params", {}))
    vec_params = dict(raw.get("vector_params", {}))

    # Sync editable SHARShaderProps
    int_params["LIT"] = 1 if sp.lit else 0
    int_params["2SID"] = 1 if sp.two_sided else 0
    int_params["ATST"] = 1 if sp.alpha_test else 0
    int_params["BLMD"] = int(sp.blend_mode)
    int_params["UVMD"] = int(sp.uv_mode)

    # Sync Base Color from Principled BSDF if present
    if mat.use_nodes and mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                bc = node.inputs["Base Color"].default_value
                col_params["DIFF"] = [float(bc[0]), float(bc[1]), float(bc[2]), float(bc[3])]
                break

    # Export linked image texture if present
    img = _find_material_image(mat)
    tex_name = sp.diffuse_texture.strip()
    if img is not None:
        if not tex_name:
            tex_name = img.name
        tex_params["TEX"] = tex_name
        if tex_name not in exported_textures:
            tex_dir = os.path.join(staging_dir, "textures")
            os.makedirs(tex_dir, exist_ok=True)
            rel_png = f"textures/{sanitize_filename(tex_name)}.png"
            abs_png = os.path.join(staging_dir, rel_png)
            if _save_image_to_png(img, abs_png):
                exported_textures[tex_name] = {
                    "name": tex_name,
                    "png": rel_png,
                    "format": sp.texture_format,
                    "has_alpha": bool(sp.translucent or sp.alpha_test or sp.blend_mode == "1"),
                }
    elif tex_name:
        tex_params["TEX"] = tex_name

    vmask = sp.vertex_mask
    if vmask < 0:
        vmask += 0x100000000

    exported_shaders[shd_name] = {
        "name": shd_name,
        "pddi_shader": sp.pddi_shader.strip() or "simple",
        "translucent": bool(sp.translucent),
        "vertex_needs": int(sp.vertex_needs),
        "vertex_mask": int(vmask),
        "tex_params": tex_params,
        "int_params": int_params,
        "float_params": float_params,
        "colour_params": col_params,
        "vector_params": vec_params,
    }
    return shd_name


def _export_mesh_object(obj, depsgraph, bin_writer, staging_dir, exported_textures, exported_shaders):
    eval_obj = obj.evaluated_get(depsgraph)
    me = eval_obj.to_mesh()
    if me is None or len(me.polygons) == 0:
        if me is not None:
            eval_obj.to_mesh_clear()
        return None

    try:
        # Apply object transform to baked world-space geometry unless it's an instanced/car local mesh
        so = obj.shar_object
        world_mat = obj.matrix_world
        apply_xform = (world_mat != Matrix.Identity(4)) and (so.dsg_type in {"entity_dsg", "intersect_dsg"})
        if apply_xform:
            me.transform(world_mat)

        me.calc_loop_triangles()
        uv_layer0 = me.uv_layers[0] if len(me.uv_layers) >= 1 else None
        uv_layer1 = me.uv_layers[1] if len(me.uv_layers) >= 2 else None
        col_attr = me.color_attributes.active_color if len(me.color_attributes) > 0 else None

        # Group triangles by material index
        tris_by_mat = {}
        for tri in me.loop_triangles:
            tris_by_mat.setdefault(tri.material_index, []).append(tri)

        primgroups = []
        mats = list(me.materials)

        for mat_idx, tris in tris_by_mat.items():
            mat = mats[mat_idx] if (0 <= mat_idx < len(mats)) else None
            shd_name = ""
            if mat is not None:
                shd_name = _serialize_material(mat, staging_dir, exported_textures, exported_shaders)

            pos_list = []
            norm_list = []
            col_list = []
            uv0_list = []
            uv1_list = []
            idx_list = []
            vert_dedup = {}

            for tri in tris:
                # Reverse winding back from Blender RHS to Pure3D LHS: (0, 2, 1)
                tri_loops = (tri.loops[0], tri.loops[2], tri.loops[1])
                tri_verts = (tri.vertices[0], tri.vertices[2], tri.vertices[1])

                for li, vi in zip(tri_loops, tri_verts):
                    co = me.vertices[vi].co
                    # Blender 4.3 corner_normals provides split/custom normals cleanly
                    cn = me.corner_normals[li].vector if len(me.corner_normals) > li else me.vertices[vi].normal

                    px, py, pz = float(co.x), float(co.z), float(co.y)
                    nx, ny, nz = float(cn.x), float(cn.z), float(cn.y)

                    u0, v0 = (0.0, 0.0)
                    if uv_layer0 is not None:
                        uv = uv_layer0.data[li].uv
                        u0, v0 = float(uv.x), float(uv.y)

                    u1, v1 = (0.0, 0.0)
                    if uv_layer1 is not None:
                        uv = uv_layer1.data[li].uv
                        u1, v1 = float(uv.x), float(uv.y)

                    r, g, b, a = (1.0, 1.0, 1.0, 1.0)
                    if col_attr is not None:
                        if col_attr.domain == "CORNER":
                            c = col_attr.data[li].color
                        else:
                            c = col_attr.data[vi].color
                        r, g, b, a = float(c[0]), float(c[1]), float(c[2]), float(c[3])

                    key = (
                        round(px, 5), round(py, 5), round(pz, 5),
                        round(nx, 4), round(ny, 4), round(nz, 4),
                        round(u0, 5), round(v0, 5),
                        round(u1, 5), round(v1, 5),
                        round(r, 3), round(g, 3), round(b, 3), round(a, 3),
                    )
                    out_vi = vert_dedup.get(key)
                    if out_vi is None:
                        out_vi = len(pos_list) // 3
                        vert_dedup[key] = out_vi
                        pos_list.extend((px, py, pz))
                        norm_list.extend((nx, ny, nz))
                        if uv_layer0 is not None:
                            uv0_list.extend((u0, v0))
                        if uv_layer1 is not None:
                            uv1_list.extend((u1, v1))
                        if col_attr is not None:
                            col_list.extend((r, g, b, a))
                    idx_list.append(out_vi)

            vcount = len(pos_list) // 3
            tcount = len(idx_list) // 3
            if vcount == 0 or tcount == 0:
                continue

            pgj = {
                "shader": shd_name,
                "vertex_count": vcount,
                "tri_count": tcount,
                "pos_offset": bin_writer.append_floats(pos_list),
                "idx_offset": bin_writer.append_uint32s(idx_list),
                "norm_offset": bin_writer.append_floats(norm_list),
            }
            if uv_layer0 is not None and uv0_list:
                pgj["uv0_offset"] = bin_writer.append_floats(uv0_list)
            if uv_layer1 is not None and uv1_list:
                pgj["uv1_offset"] = bin_writer.append_floats(uv1_list)
            if col_attr is not None and col_list:
                pgj["col_offset"] = bin_writer.append_floats(col_list)
            primgroups.append(pgj)

        if not primgroups:
            return None

        mname = so.p3d_name.strip() or obj.name
        entry = {
            "name": mname,
            "dsg_type": so.dsg_type,
            "cast_shadow": bool(so.cast_shadow),
            "has_alpha": bool(so.has_alpha),
            "primgroups": primgroups,
        }
        if so.wrapper_name.strip():
            entry["wrapper_name"] = so.wrapper_name.strip()
        return entry
    finally:
        eval_obj.to_mesh_clear()


def _serialize_collision_volume_obj(obj, parent_inv, joint_mats_inv=None):
    so = obj.shar_object
    vtype = so.vol_type
    local_mat = parent_inv @ obj.matrix_world
    obj_ref = int(so.vol_obj_ref_index)
    if joint_mats_inv and vtype != "bbox" and 0 <= obj_ref < len(joint_mats_inv):
        local_mat = joint_mats_inv[obj_ref] @ local_mat
    loc, rot_q, scale = local_mat.decompose()
    rot_m = rot_q.to_matrix()

    vj = {
        "type": vtype,
        "position": bl_to_p3d_vec(loc),
        "obj_ref_index": obj_ref,
        "owner_index": int(so.vol_owner_index),
    }

    if vtype == "obbox":
        c0 = Vector((rot_m[0][0], rot_m[1][0], rot_m[2][0])).normalized()
        c1 = Vector((rot_m[0][1], rot_m[1][1], rot_m[2][1])).normalized()
        c2 = Vector((rot_m[0][2], rot_m[1][2], rot_m[2][2])).normalized()
        a0 = Vector(bl_to_p3d_vec(c0)).normalized()
        a1 = Vector(bl_to_p3d_vec(c1)).normalized()
        a2 = Vector(bl_to_p3d_vec(c2)).normalized()
        # Keep right-handed Pure3D basis (det > 0) by flipping symmetric 3rd axis if needed
        if a0.cross(a1).dot(a2) < 0.0:
            a2 = -a2
        vj["axes"] = [
            [float(a0.x), float(a0.y), float(a0.z)],
            [float(a1.x), float(a1.y), float(a1.z)],
            [float(a2.x), float(a2.y), float(a2.z)],
        ]
        vj["lengths"] = [
            max(abs(float(scale.x)), 1e-4),
            max(abs(float(scale.y)), 1e-4),
            max(abs(float(scale.z)), 1e-4),
        ]
    elif vtype == "sphere":
        r = max(abs(float(scale.x)), abs(float(scale.y)), abs(float(scale.z)), 1e-4)
        vj["radius"] = r
    elif vtype in ("cylinder", "capsule"):
        axis_bl = Vector((rot_m[0][2], rot_m[1][2], rot_m[2][2])).normalized()
        vj["axis"] = bl_to_p3d_vec(axis_bl)
        vj["radius"] = max((abs(float(scale.x)) + abs(float(scale.y))) * 0.5, 1e-4)
        vj["length"] = max(abs(float(scale.z)), 1e-4)
        vj["flat_end"] = (vtype == "cylinder") or bool(so.vol_flat_end)
    elif vtype == "wall":
        n_bl = Vector((rot_m[0][2], rot_m[1][2], rot_m[2][2])).normalized()
        vj["normal"] = bl_to_p3d_vec(n_bl)

    vol_children = [ch for ch in obj.children if ch.shar_object.shar_kind == "COLLISION_VOLUME"]
    if vol_children:
        vj["children"] = [_serialize_collision_volume_obj(ch, parent_inv, joint_mats_inv) for ch in vol_children]
    return vj


def _export_collision_object(obj):
    so = obj.shar_object
    cname = so.p3d_name.strip() or obj.name.removeprefix("COL_")
    parent_inv = obj.matrix_world.inverted()
    vol_children = [ch for ch in obj.children if ch.shar_object.shar_kind == "COLLISION_VOLUME"]
    if not vol_children:
        return None

    meta = {}
    joint_mats_inv = None
    if so.col_raw_meta_json:
        try:
            meta = json.loads(so.col_raw_meta_json)
            if "joint_world_mats" in meta:
                joint_mats_inv = [p3d_to_bl_mat(m).inverted() for m in meta["joint_world_mats"]]
        except Exception:
            meta = {}

    if len(vol_children) == 1:
        root_vol = _serialize_collision_volume_obj(vol_children[0], parent_inv, joint_mats_inv)
    else:
        root_vol = {
            "type": "bbox",
            "position": [0.0, 0.0, 0.0],
            "obj_ref_index": 0,
            "owner_index": 0,
            "children": [_serialize_collision_volume_obj(ch, parent_inv, joint_mats_inv) for ch in vol_children],
        }

    entry = {
        "name": cname,
        "dsg_type": so.dsg_type if so.dsg_type in {"collision", "static_phys_dsg", "dyna_phys_dsg", "insta_static_phys_dsg", "anim_coll_dsg"} else "collision",
        "static": bool(so.col_static),
        "default_area": int(so.col_default_area),
        "can_spin": bool(so.col_can_spin),
        "can_roll": bool(so.col_can_roll),
        "can_slide": bool(so.col_can_slide),
        "can_bounce": bool(so.col_can_bounce),
        "string_data": so.col_string_data or "NoData",
        "num_sub_object": int(so.col_num_sub_object),
        "volume": root_vol,
    }
    if so.wrapper_name.strip():
        entry["wrapper_name"] = so.wrapper_name.strip()
    if "owners" in meta:
        entry["owners"] = meta["owners"]
    if "self_collisions" in meta:
        entry["self_collisions"] = meta["self_collisions"]
    return entry


def _export_spline_obj(obj):
    so = obj.shar_object
    cvs = []
    if obj.type == "CURVE" and obj.data.splines:
        sp = obj.data.splines[0]
        mat = obj.matrix_world
        if sp.type == "BEZIER":
            for bp in sp.bezier_points:
                cvs.append(bl_to_p3d_vec(mat @ bp.co))
        else:
            for pt in sp.points:
                cvs.append(bl_to_p3d_vec(mat @ Vector((pt.co.x, pt.co.y, pt.co.z))))

    entry = {
        "name": so.p3d_name.strip() or obj.name,
        "cvs": cvs,
    }
    if so.has_rail_cam:
        entry["rail_cam"] = {
            "name": so.rail_name or entry["name"],
            "behaviour": int(so.rail_behaviour),
            "min_radius": float(so.rail_min_radius),
            "max_radius": float(so.rail_max_radius),
            "track_rail": int(so.rail_track_rail),
            "track_dist": float(so.rail_track_dist),
            "reverse_sense": int(so.rail_reverse_sense),
            "fov": float(so.rail_fov),
            "target_offset": bl_to_p3d_vec(so.rail_target_offset),
            "axis_play": bl_to_p3d_vec(so.rail_axis_play),
            "position_lag": float(so.rail_position_lag),
            "target_lag": float(so.rail_target_lag),
        }
    return entry


def _export_locator_object(obj):
    so = obj.shar_object
    lname = so.p3d_name.strip() or obj.name
    data_elems = []
    if so.locator_data_str.strip():
        for tok in so.locator_data_str.split(","):
            tok = tok.strip()
            if tok:
                try:
                    data_elems.append(int(tok))
                except ValueError:
                    pass

    triggers = []
    splines = []
    for ch in obj.children:
        ckind = ch.shar_object.shar_kind
        if ckind == "TRIGGER_VOLUME":
            loc, rot_q, scale = ch.matrix_world.decompose()
            rot_mat = rot_q.to_matrix().to_4x4()
            rot_mat.translation = loc
            triggers.append({
                "name": ch.shar_object.p3d_name.strip() or ch.name,
                "trigger_type": int(ch.shar_object.trigger_type),
                "scale": [
                    max(abs(float(scale.x)), 1e-4),
                    max(abs(float(scale.z)), 1e-4),
                    max(abs(float(scale.y)), 1e-4),
                ],
                "matrix": bl_to_p3d_mat(rot_mat),
            })
        elif ckind == "SPLINE":
            splines.append(_export_spline_obj(ch))

    entry = {
        "name": lname,
        "locator_type": int(so.locator_type),
        "position": bl_to_p3d_vec(obj.matrix_world.translation),
        "data_elements": data_elems,
    }
    if triggers:
        entry["triggers"] = triggers
    if splines:
        entry["splines"] = splines
    if so.has_extra_matrix:
        entry["extra_matrix"] = bl_to_p3d_mat(obj.matrix_world)
    return entry


def _export_fence_object(obj):
    so = obj.shar_object
    mat = obj.matrix_world
    p0 = None
    p1 = None
    if obj.type == "MESH" and len(obj.data.vertices) >= 2:
        p0 = mat @ obj.data.vertices[0].co
        p1 = mat @ obj.data.vertices[1].co
    elif obj.type == "CURVE" and obj.data.splines and len(obj.data.splines[0].points) >= 2:
        pts = obj.data.splines[0].points
        p0 = mat @ Vector((pts[0].co.x, pts[0].co.y, pts[0].co.z))
        p1 = mat @ Vector((pts[1].co.x, pts[1].co.y, pts[1].co.z))
    if p0 is None or p1 is None:
        return None

    s = Vector(bl_to_p3d_vec(p0))
    e = Vector(bl_to_p3d_vec(p1))
    d = e - s
    # Horizontal normal in Pure3D XZ plane
    n = Vector((-d.z, 0.0, d.x))
    if n.length > 1e-6:
        n.normalize()
    else:
        n = Vector((0.0, 0.0, 1.0))

    return {
        "kind": so.fence_kind,
        "start": [float(s.x), float(s.y), float(s.z)],
        "end": [float(e.x), float(e.y), float(e.z)],
        "normal": [float(n.x), float(n.y), float(n.z)],
    }


def export_p3d(
    context,
    filepath,
    scope="SCENE",
    use_base_p3d=True,
    base_p3d="",
    run_p3d2dsg=False,
    run_p3dgendsg=False,
    run_road_optimizer=False,
):
    """Export Blender scene objects to a SHAR .p3d file via p3d_bridge.exe."""
    out_abs = os.path.abspath(filepath)
    staging_dir = tempfile.mkdtemp(prefix="blender_shar_export_")

    try:
        objs = _collect_export_objects(context, scope)
        depsgraph = context.evaluated_depsgraph_get()
        bin_writer = _BinWriter()

        exported_textures = {}
        exported_shaders = {}
        meshes = []
        collisions = []
        locators = []
        top_splines = []
        intersections = []
        roads = []
        fences = []
        pedpaths = []

        for obj in objs:
            so = obj.shar_object
            kind = so.shar_kind
            if kind == "IGNORE":
                continue

            if kind == "MESH" and obj.type == "MESH":
                mj = _export_mesh_object(obj, depsgraph, bin_writer, staging_dir, exported_textures, exported_shaders)
                if mj:
                    meshes.append(mj)

            elif kind == "COLLISION":
                cj = _export_collision_object(obj)
                if cj:
                    collisions.append(cj)

            elif kind == "LOCATOR":
                locators.append(_export_locator_object(obj))

            elif kind == "SPLINE" and (obj.parent is None or obj.parent.shar_object.shar_kind != "LOCATOR"):
                top_splines.append(_export_spline_obj(obj))

            elif kind == "INTERSECTION":
                r = max(float(so.intersection_radius), abs(float(obj.scale.x)), 0.1)
                intersections.append({
                    "name": so.p3d_name.strip() or obj.name,
                    "centre": bl_to_p3d_vec(obj.matrix_world.translation),
                    "radius": r,
                    "intersection_type": int(so.intersection_type),
                })

            elif kind == "ROAD":
                segs = []
                for ch in obj.children:
                    if ch.shar_object.shar_kind == "ROAD_SEGMENT":
                        scale_m = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
                        if ch.shar_object.road_seg_scale_matrix_json:
                            try:
                                parsed = json.loads(ch.shar_object.road_seg_scale_matrix_json)
                                if len(parsed) == 16:
                                    scale_m = parsed
                            except Exception:
                                pass
                        segs.append({
                            "name": ch.shar_object.p3d_name.strip() or ch.name,
                            "data_name": ch.shar_object.road_seg_data_name.strip() or ch.name,
                            "hierarchy_matrix": bl_to_p3d_mat(ch.matrix_world),
                            "scale_matrix": scale_m,
                        })
                roads.append({
                    "name": so.p3d_name.strip() or obj.name,
                    "road_type": int(so.road_type),
                    "start_intersection": so.road_start_intersection,
                    "end_intersection": so.road_end_intersection,
                    "density": int(so.road_density),
                    "speed": int(so.road_speed),
                    "segments": segs,
                })

            elif kind == "FENCE":
                fj = _export_fence_object(obj)
                if fj:
                    fences.append(fj)

            elif kind == "PEDPATH" and obj.type == "CURVE" and obj.data.splines:
                pts = []
                sp = obj.data.splines[0]
                mat = obj.matrix_world
                if sp.type == "BEZIER":
                    for bp in sp.bezier_points:
                        pts.append(bl_to_p3d_vec(mat @ bp.co))
                else:
                    for pt in sp.points:
                        pts.append(bl_to_p3d_vec(mat @ Vector((pt.co.x, pt.co.y, pt.co.z))))
                if len(pts) >= 2:
                    pedpaths.append({"points": pts})

        road_seg_data = []
        if roads and context.scene.shar_scene.road_segment_data_json:
            try:
                road_seg_data = json.loads(context.scene.shar_scene.road_segment_data_json)
            except Exception:
                road_seg_data = []

        scene_json = {
            "version": 1,
            "geometry_bin": "geometry.bin",
            "textures": list(exported_textures.values()),
            "shaders": list(exported_shaders.values()),
            "meshes": meshes,
            "collisions": collisions,
            "locators": locators,
            "splines": top_splines,
            "intersections": intersections,
            "road_segment_data": road_seg_data,
            "roads": roads,
            "fences": fences,
            "pedpaths": pedpaths,
        }

        with open(os.path.join(staging_dir, "geometry.bin"), "wb") as f:
            f.write(bin_writer.buf)
        with open(os.path.join(staging_dir, "scene.json"), "w", encoding="utf-8") as f:
            json.dump(scene_json, f, indent=2)

        effective_base = ""
        if use_base_p3d:
            cand = base_p3d or context.scene.shar_scene.source_p3d
            if cand:
                cand_abs = bpy.path.abspath(cand)
                if os.path.isfile(cand_abs):
                    effective_base = cand_abs

        os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
        pack_msg = pack_p3d(staging_dir, out_abs, base_p3d=effective_base)

        # Optional SHAR Pure3D CLI post-processing steps
        post_msgs = []
        if run_p3d2dsg:
            post_msgs.append(run_cli_tool("p3d2dsg.exe", ["-o", out_abs, out_abs]))
        if run_p3dgendsg:
            post_msgs.append(run_cli_tool("p3dgendsg.exe", ["-o", out_abs, out_abs]))
        if run_road_optimizer:
            post_msgs.append(run_cli_tool("roadOptimizer.exe", ["-o", out_abs, out_abs]))

        return pack_msg, post_msgs
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
