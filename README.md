# Blender SHAR Tools (`blender_shar`)

Modern **Blender 4.3+** asset and map editor for *The Simpsons: Hit & Run* (`.p3d`), powered by the 32-bit Pure3D `toollib` bridge (`p3d_bridge.exe`).

## Features

- **Asset Editing**:
  - Import & export `tlMeshChunk`, `tlEntityDSGChunk`, `tlIntersectDSGChunk`, and meshes inside DSG wrappers (`tlStaticPhysDSGChunk`, `tlDynaPhysDSGChunk`, `tlAnimCollDSGChunk`, `tlAnimDSGChunk`, `tlInsta*`).
  - Automatic coordinate conversion (Pure3D LHS Y-up ↔ Blender RHS Z-up) with triangle winding reversal so normals stay outward.
  - Preserves up to 2 UV maps, vertex colors (`Color`), split normals, and Pure3D FourCC shader parameters (`TEX`, `LIT`, `2SID`, `ATST`, `BLMD`, `UVMD`, `DIFF`, etc.).
  - Extracts DXT1/DXT3/DXT5/PNG/BMP Pure3D textures to PNG on import and re-packs as PNG or DXT1/3/5 on export via `toollib` + `s3tc.lib`.
  - Full collision volume tree editing (`OBBox`, `Sphere`, `Cylinder`, `Capsule`, `Wall`, `BBox`) while preserving composite drawable owners & self-collision metadata.
- **Map Editing (WorldBuilder / TrackEditor replacement)**:
  - Import, visually edit, create, and export:
    - **WB Locators** (Event, Script, Car Start, Dynamic Zone, Interior Entrance, Action, Camera, Coin, etc.)
    - **Trigger Volumes** (Box & Sphere, parented to Locators)
    - **Splines & Rail Cameras** (`tlWBSplineChunk` + `tlWBRailCamChunk`)
    - **Road Intersections & Road Segments** (`tlIntersectionChunk`, `tlRoadChunk`, `tlRoadSegmentDataChunk`)
    - **Fences / Walls** (`tlFenceDSGChunk`, `tlFenceLineChunk`, `tlWallChunk`)
    - **Pedestrian Paths** (`tlPedpathChunk`)
- **Non-Destructive Patch Mode (`--base`)**:
  - Exporting with **Patch Base P3D** enabled preserves skeletons, animations, particle systems, composite drawables, cameras, physics objects, and untouched DSG wrappers from the original `.p3d` while replacing only the meshes, collisions, shaders, textures, or map entities you edited.

## Installation (Blender 4.3.2)

### Option A — Install from Disk (Recommended)
1. Zip the `c:\ipworkingmain\Simpsons\tools\blender_shar` folder into `blender_shar.zip` (so `blender_shar/__init__.py` is inside the zip).
2. In Blender 4.3.2, open **Edit → Preferences → Get Extensions** (or **Add-ons**), click the top-right drop-down menu (`⌄`), and choose **Install from Disk...**.
3. Select `blender_shar.zip`.
4. Verify the paths in the add-on Preferences:
   - `p3d_bridge.exe Path`: `c:\ipworkingmain\Simpsons\tools\p3d_bridge\bin\p3d_bridge.exe`
   - `Pure3D CLI Tools Folder`: `c:\ipworkingmain\Simpsons\game\libs\pure3d\tools\commandline\bin`

### Option B — Direct Symlink / Copy
Copy (or `mklink /J`) `c:\ipworkingmain\Simpsons\tools\blender_shar` into:
```
%APPDATA%\Blender Foundation\Blender\4.3\scripts\addons\blender_shar
```
Then enable **"Simpsons: Hit & Run P3D Tools"** in **Edit → Preferences → Add-ons**.

## Workflow

1. **File → Import → Simpsons: Hit & Run (.p3d)** (or open the 3D Viewport sidebar with `N` → **SHAR** tab → **Import .p3d**).
2. Edit geometry, UVs, vertex colors, materials/shaders, collision boxes/spheres, or map locators/triggers/fences/ped paths.
3. Add new map entities from **SHAR → SHAR Map Editor**.
4. **File → Export → Simpsons: Hit & Run (.p3d)** with **Patch Base P3D** enabled to update an existing car/zone/terra file safely, or disabled to create a standalone `.p3d`.
