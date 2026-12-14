"""Subprocess bridge to 32-bit p3d_bridge.exe, Pure3D CLI tools, and coordinate conversions."""

import json
import os
import subprocess
from mathutils import Matrix, Vector

DEFAULT_BRIDGE_EXE = r"c:\ipworkingmain\Simpsons\tools\p3d_bridge\bin\p3d_bridge.exe"
DEFAULT_CLI_TOOLS_DIR = r"c:\ipworkingmain\Simpsons\game\libs\pure3d\tools\commandline\bin"

# Swap Y and Z matrix (Pure3D LHS Y-up <-> Blender RHS Z-up)
_SWAP_YZ = Matrix((
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
))


def get_bridge_exe(context=None):
    """Resolve the path to p3d_bridge.exe from add-on preferences or defaults."""
    import bpy
    addon = bpy.context.preferences.addons.get(__package__)
    if addon and getattr(addon.preferences, "bridge_exe", ""):
        path = addon.preferences.bridge_exe
        if os.path.isfile(path):
            return path
    # Check relative to addon folder (../p3d_bridge/bin/p3d_bridge.exe)
    rel = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "p3d_bridge", "bin", "p3d_bridge.exe"))
    if os.path.isfile(rel):
        return rel
    return DEFAULT_BRIDGE_EXE


def get_cli_tools_dir(context=None):
    """Resolve the Pure3D commandline bin directory."""
    import bpy
    addon = bpy.context.preferences.addons.get(__package__)
    if addon and getattr(addon.preferences, "cli_tools_dir", ""):
        path = addon.preferences.cli_tools_dir
        if os.path.isdir(path):
            return path
    return DEFAULT_CLI_TOOLS_DIR


def _run_proc(cmd, cwd=None):
    """Execute a subprocess without flashing a console window on Windows."""
    kwargs = {}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = si
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout, proc.stderr


def inspect_p3d(p3d_path):
    """Run `p3d_bridge inspect <file.p3d>` and return parsed JSON dict."""
    exe = get_bridge_exe()
    if not os.path.isfile(exe):
        raise FileNotFoundError(f"p3d_bridge.exe not found at: {exe}")
    out, _ = _run_proc([exe, "inspect", p3d_path])
    return json.loads(out)


def unpack_p3d(p3d_path, out_dir, no_textures=False):
    """Run `p3d_bridge unpack <file.p3d> <out_dir>` and return stdout summary."""
    exe = get_bridge_exe()
    if not os.path.isfile(exe):
        raise FileNotFoundError(f"p3d_bridge.exe not found at: {exe}")
    os.makedirs(out_dir, exist_ok=True)
    cmd = [exe, "unpack", p3d_path, out_dir]
    if no_textures:
        cmd.append("--no-textures")
    out, _ = _run_proc(cmd)
    return out.strip()


def pack_p3d(in_dir, output_p3d, base_p3d=""):
    """Run `p3d_bridge pack <in_dir> <output.p3d> [--base <base.p3d>]`."""
    exe = get_bridge_exe()
    if not os.path.isfile(exe):
        raise FileNotFoundError(f"p3d_bridge.exe not found at: {exe}")
    cmd = [exe, "pack", in_dir, output_p3d]
    if base_p3d and os.path.isfile(base_p3d):
        cmd.extend(["--base", base_p3d])
    out, _ = _run_proc(cmd)
    return out.strip()


def run_cli_tool(tool_exe_name, args):
    """Invoke a compiled Pure3D CLI tool (e.g., p3d2dsg.exe, p3dgendsg.exe, roadOptimizer.exe)."""
    tools_dir = get_cli_tools_dir()
    exe = os.path.join(tools_dir, tool_exe_name)
    if not os.path.isfile(exe):
        raise FileNotFoundError(f"Pure3D CLI tool not found: {exe}")
    out, _ = _run_proc([exe] + list(args))
    return out.strip()


# ---------------------------------------------------------------------------
# Coordinate system conversions: Pure3D (LHS Y-up) <-> Blender (RHS Z-up)
# ---------------------------------------------------------------------------

def p3d_to_bl_vec(v):
    """Convert Pure3D (x, y, z) to Blender (x, z, y)."""
    return Vector((float(v[0]), float(v[2]), float(v[1])))


def bl_to_p3d_vec(v):
    """Convert Blender (x, y, z) to Pure3D [x, z, y]."""
    return [float(v[0]), float(v[2]), float(v[1])]


def p3d_to_bl_mat(m16):
    """Convert row-major Pure3D 4x4 matrix (row-vector) to Blender Matrix (column-vector)."""
    if not m16 or len(m16) != 16:
        return Matrix.Identity(4)
    mp = Matrix((
        (m16[0], m16[1], m16[2], m16[3]),
        (m16[4], m16[5], m16[6], m16[7]),
        (m16[8], m16[9], m16[10], m16[11]),
        (m16[12], m16[13], m16[14], m16[15]),
    ))
    return _SWAP_YZ @ mp.transposed() @ _SWAP_YZ


def bl_to_p3d_mat(mat_bl):
    """Convert Blender Matrix (column-vector) to row-major Pure3D 16-float list."""
    mp = (_SWAP_YZ @ mat_bl @ _SWAP_YZ).transposed()
    return [
        float(mp[0][0]), float(mp[0][1]), float(mp[0][2]), float(mp[0][3]),
        float(mp[1][0]), float(mp[1][1]), float(mp[1][2]), float(mp[1][3]),
        float(mp[2][0]), float(mp[2][1]), float(mp[2][2]), float(mp[2][3]),
        float(mp[3][0]), float(mp[3][1]), float(mp[3][2]), float(mp[3][3]),
    ]


def sanitize_filename(name):
    out = []
    for ch in name:
        if ch.isalnum() or ch in "_-.":
            out.append(ch)
        else:
            out.append("_")
    return "".join(out) or "unnamed"
