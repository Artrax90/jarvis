"""
J.A.R.V.I.S. Walnut Vertical Smart Speaker Enclosure (Blender 5.x script)
V2:
  - 190 x 190 x 300 mm, 12 mm walnut walls
  - Dedicated 35 mm FRONT FIBER-OPTIC BAY (gentle bend radius for 0.75-1.0 mm PMMA fibers!)
  - Completely SEALED rear acoustic chamber (166 x 123 x 131 mm ≈ 2.67 L, felt-lined) + centered 50x50 mm speakers
  - Curved glowing optical fiber strands (from LED strip into all front star holes)
  - Full color-coded wiring harness in collection 07_Wiring (5V, 3.3V, GND, SPI, I2C, I2S, UART, Data, Speaker)
Run:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background --python D:/antigravity/migrate/blender/build_jarvis_enclosure.py
"""
import math
import random
import os
import bpy
import bmesh
from mathutils import Vector

OUT_DIR = r"D:\antigravity\migrate\blender"
os.makedirs(OUT_DIR, exist_ok=True)
BLEND_PATH = os.path.join(OUT_DIR, "jarvis_walnut_speaker.blend")
PREVIEW_PATH = os.path.join(OUT_DIR, "jarvis_blender_preview.png")
INTERIOR_PREVIEW_PATH = os.path.join(OUT_DIR, "jarvis_blender_interior.png")

MM = 0.001

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'
scene.unit_settings.scale_length = 1.0


def make_collection(name):
    col = bpy.data.collections.new(name)
    scene.collection.children.link(col)
    return col


def link_to_col(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


# ---------- Materials ----------
def mat_walnut():
    m = bpy.data.materials.new("Walnut_Wood")
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.42
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (18.0, 18.0, 4.0)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 3.2
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Distortion"].default_value = 1.8
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.055, 0.025, 0.012, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.165, 0.078, 0.036, 1.0)
    nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return m


def mat_solid(name, rgba, roughness=0.5, metallic=0.0):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m


def mat_emission(name, rgba, strength=8.0):
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = rgba
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return m


def add_box(name, size_mm, loc_mm, col, mat, bevel_mm=0.0):
    sx, sy, sz = size_mm[0] * MM, size_mm[1] * MM, size_mm[2] * MM
    lx, ly, lz = loc_mm[0] * MM, loc_mm[1] * MM, loc_mm[2] * MM
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(lx, ly, lz))
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(scale=True)
    if bevel_mm > 0:
        bev = obj.modifiers.new("Bevel", 'BEVEL')
        bev.width = bevel_mm * MM
        bev.segments = 3
        bpy.ops.object.modifier_apply(modifier=bev.name)
    obj.data.materials.append(mat)
    link_to_col(obj, col)
    return obj


def add_cyl(name, radius_mm, depth_mm, loc_mm, rot_deg, col, mat, verts=48):
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=verts,
        radius=radius_mm * MM,
        depth=depth_mm * MM,
        location=(loc_mm[0] * MM, loc_mm[1] * MM, loc_mm[2] * MM),
        rotation=tuple(math.radians(a) for a in rot_deg),
    )
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    link_to_col(obj, col)
    return obj


def add_ring(name, outer_r_mm, inner_r_mm, depth_mm, loc_mm, col, mat, segs=64):
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    col.objects.link(obj)
    bm = bmesh.new()
    ro = outer_r_mm * MM
    ri = inner_r_mm * MM
    hz = (depth_mm * MM) * 0.5
    top_o, top_i, bot_o, bot_i = [], [], [], []
    for i in range(segs):
        a = 2.0 * math.pi * i / segs
        ca, sa = math.cos(a), math.sin(a)
        top_o.append(bm.verts.new((ca * ro, sa * ro, hz)))
        top_i.append(bm.verts.new((ca * ri, sa * ri, hz)))
        bot_o.append(bm.verts.new((ca * ro, sa * ro, -hz)))
        bot_i.append(bm.verts.new((ca * ri, sa * ri, -hz)))
    for i in range(segs):
        j = (i + 1) % segs
        bm.faces.new((top_o[i], top_o[j], top_i[j], top_i[i]))
        bm.faces.new((bot_i[i], bot_i[j], bot_o[j], bot_o[i]))
        bm.faces.new((top_o[i], bot_o[i], bot_o[j], top_o[j]))
        bm.faces.new((top_i[j], bot_i[j], bot_i[i], top_i[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    obj.location = (loc_mm[0] * MM, loc_mm[1] * MM, loc_mm[2] * MM)
    obj.data.materials.append(mat)
    return obj


def add_curve_tube(name, pts_mm, radius_mm, col, mat, smooth=True):
    curve_data = bpy.data.curves.new(name=name, type='CURVE')
    curve_data.dimensions = '3D'
    curve_data.bevel_depth = radius_mm * MM
    curve_data.bevel_resolution = 3
    if smooth:
        sp = curve_data.splines.new('NURBS')
        sp.points.add(len(pts_mm) - 1)
        for i, p in enumerate(pts_mm):
            sp.points[i].co = (p[0] * MM, p[1] * MM, p[2] * MM, 1.0)
        sp.use_endpoint_u = True
        sp.resolution_u = 10
    else:
        sp = curve_data.splines.new('POLY')
        sp.points.add(len(pts_mm) - 1)
        for i, p in enumerate(pts_mm):
            sp.points[i].co = (p[0] * MM, p[1] * MM, p[2] * MM, 1.0)
    obj = bpy.data.objects.new(name, curve_data)
    obj.data.materials.append(mat)
    col.objects.link(obj)
    return obj


def bool_cut(target, cutter):
    mod = target.modifiers.new("Cut", 'BOOLEAN')
    mod.operation = 'DIFFERENCE'
    mod.solver = 'EXACT'
    mod.object = cutter
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter, do_unlink=True)


# ---------- Collections ----------
col_wood = make_collection("01_Enclosure_Walnut")
col_rings = make_collection("02_Top_Rings_48_16")
col_acoust = make_collection("03_Acoustic_Chamber")
col_elec = make_collection("04_Electronics")
col_stars = make_collection("05_Fiber_Optic_Stars")
col_studio = make_collection("06_Studio_Scene")
col_wires = make_collection("07_Wiring")
col_mounts = make_collection("08_Mounts_Fasteners")

# ---------- Materials ----------
m_walnut = mat_walnut()
m_black = mat_solid("Matte_Black", (0.04, 0.04, 0.045, 1.0), roughness=0.55)
m_felt = mat_solid("Acoustic_Felt", (0.10, 0.10, 0.11, 1.0), roughness=0.95)
m_plywood = mat_solid("Inner_Bulkhead_Plywood", (0.36, 0.25, 0.15, 1.0), roughness=0.72)
m_pcb_dark = mat_solid("PCB_Dark", (0.04, 0.08, 0.14, 1.0), roughness=0.45)
m_pcb_blue = mat_solid("PCB_Blue", (0.04, 0.22, 0.45, 1.0), roughness=0.40)
m_pcb_purple = mat_solid("PCB_Purple", (0.28, 0.10, 0.42, 1.0), roughness=0.40)
m_pcb_green = mat_solid("PCB_Green", (0.06, 0.34, 0.16, 1.0), roughness=0.40)
m_metal = mat_solid("Metal_Silver", (0.72, 0.74, 0.76, 1.0), roughness=0.25, metallic=0.95)
m_gold = mat_solid("Gold_Patch", (0.85, 0.65, 0.22, 1.0), roughness=0.28, metallic=0.92)
m_cyan_glow = mat_emission("LED_Cyan_Glow", (0.18, 0.85, 1.0, 1.0), strength=6.5)
m_star_cyan = mat_emission("Star_Cyan", (0.45, 0.90, 1.0, 1.0), strength=9.0)
m_star_warm = mat_emission("Star_Warm", (1.0, 0.93, 0.82, 1.0), strength=7.0)
m_fiber_strand = mat_emission("Fiber_Strand_Glow", (0.20, 0.75, 0.95, 1.0), strength=2.6)
m_screen_face = mat_emission("Screen_Face", (0.03, 0.12, 0.16, 1.0), strength=1.5)
m_green_ok = mat_emission("CO2_Green", (0.18, 0.80, 0.44, 1.0), strength=4.0)
m_cap_body = mat_solid("Cap_Black", (0.05, 0.05, 0.06, 1.0), roughness=0.35)
m_brass = mat_solid("Brass_Standoff", (0.82, 0.64, 0.24, 1.0), roughness=0.28, metallic=0.95)
m_rubber = mat_solid("Silicone_Gasket", (0.14, 0.14, 0.16, 1.0), roughness=0.88)
m_bracket = mat_solid("Printed_Bracket_PETG", (0.18, 0.20, 0.24, 1.0), roughness=0.50)
m_terminal = mat_solid("Terminal_Block_Orange", (0.88, 0.42, 0.12, 1.0), roughness=0.45)

# Wire materials (color-coded matching our schematic!)
mw_5v = mat_solid("Wire_5V_Red", (0.86, 0.12, 0.12, 1.0), roughness=0.38)
mw_gnd = mat_solid("Wire_GND_Black", (0.06, 0.06, 0.07, 1.0), roughness=0.45)
mw_3v3 = mat_solid("Wire_3V3_Orange", (0.95, 0.48, 0.08, 1.0), roughness=0.38)
mw_i2c = mat_solid("Wire_I2C_Teal", (0.10, 0.72, 0.76, 1.0), roughness=0.38)
mw_spi = mat_solid("Wire_SPI_Purple", (0.62, 0.22, 0.82, 1.0), roughness=0.38)
mw_i2s = mat_solid("Wire_I2S_Blue", (0.18, 0.46, 0.92, 1.0), roughness=0.38)
mw_data = mat_solid("Wire_Data_Yellow", (0.95, 0.82, 0.12, 1.0), roughness=0.38)
mw_spk = mat_solid("Wire_Speaker_Green", (0.16, 0.72, 0.34, 1.0), roughness=0.38)
mw_uart = mat_solid("Wire_UART_White", (0.86, 0.88, 0.92, 1.0), roughness=0.40)

# ---------- Outer Dimensions (mm) ----------
W, D, H = 190.0, 190.0, 300.0
WALL = 12.0
INNER_W = W - 2 * WALL        # 166 mm
INNER_D = D - 2 * WALL        # 166 mm (Y: -83 .. +83)
DIVIDER_Z = 148.0
FOOT_H = 6.0

# Dedicated 35 mm FRONT FIBER-OPTIC BAY (gentle bend radius for PMMA fibers!)
OPTIC_BAY_D = 35.0
BULKHEAD_T = 8.0
BULKHEAD_Y = -INNER_D * 0.5 + OPTIC_BAY_D + BULKHEAD_T * 0.5  # -83 + 35 + 4 = -44 mm
ACOUST_FRONT_Y = BULKHEAD_Y + BULKHEAD_T * 0.5                # -40 mm
ACOUST_BACK_Y = INNER_D * 0.5                                 # +83 mm
ACOUST_D = ACOUST_BACK_Y - ACOUST_FRONT_Y                     # 123 mm (2.67 L!)
ACOUST_YC = (ACOUST_FRONT_Y + ACOUST_BACK_Y) * 0.5            # +21.5 mm

# 1. Rubber feet
for fx in (-72, 72):
    for fy in (-72, 72):
        add_cyl(f"Rubber_Foot_{fx}_{fy}", 12, FOOT_H, (fx, fy, FOOT_H * 0.5), (0, 0, 0), col_wood, m_black, verts=24)

# 2. Hollow Walnut Outer Shell
add_box("Bottom_Panel", (W, D, WALL), (0, 0, FOOT_H + WALL * 0.5), col_wood, m_walnut, bevel_mm=2.0)

front = add_box("Front_Panel", (W, WALL, H - 2 * WALL), (0, -D * 0.5 + WALL * 0.5, FOOT_H + H * 0.5), col_wood, m_walnut, bevel_mm=2.0)
disp_z = FOOT_H + 215.0
cut_disp = add_cyl("Cut_GC9A01", 21.0, 30.0, (0, -D * 0.5 + WALL * 0.5, disp_z), (90, 0, 0), col_wood, m_black)
bool_cut(front, cut_disp)
cut_mic = add_cyl("Cut_Mic", 1.8, 30.0, (0, -D * 0.5 + WALL * 0.5, disp_z - 39.0), (90, 0, 0), col_wood, m_black)
bool_cut(front, cut_mic)

back = add_box("Back_Panel", (W, WALL, H - 2 * WALL), (0, D * 0.5 - WALL * 0.5, FOOT_H + H * 0.5), col_wood, m_walnut, bevel_mm=2.0)
cut_usb = add_box("Cut_USBC", (14.0, 30.0, 8.0), (0, D * 0.5 - WALL * 0.5, FOOT_H + 26.0), col_wood, m_black)
bool_cut(back, cut_usb)

left_wall = add_box("Left_Panel", (WALL, INNER_D, H - 2 * WALL), (-W * 0.5 + WALL * 0.5, 0, FOOT_H + H * 0.5), col_wood, m_walnut, bevel_mm=2.0)
right_wall = add_box("Right_Panel", (WALL, INNER_D, H - 2 * WALL), (W * 0.5 - WALL * 0.5, 0, FOOT_H + H * 0.5), col_wood, m_walnut, bevel_mm=2.0)

spk_z = FOOT_H + 80.0
for side_obj, sx in ((left_wall, -W * 0.5 + WALL * 0.5), (right_wall, W * 0.5 - WALL * 0.5)):
    c_spk = add_cyl("Cut_Spk", 24.0, 30.0, (sx, ACOUST_YC, spk_z), (0, 90, 0), col_wood, m_black)
    bool_cut(side_obj, c_spk)

# Upper ventilation slots on RIGHT panel for SCD41 CO2 sensor
for vz in (FOOT_H + 258.0, FOOT_H + 272.0):
    c_vent = add_box("Cut_SCD_Vent", (30.0, 92.0, 5.0), (W * 0.5 - WALL * 0.5, 10.0, vz), col_wood, m_black)
    bool_cut(right_wall, c_vent)

# Top walnut lid with concentric ring grooves
top_z = FOOT_H + H - WALL * 0.5
top_lid = add_box("Top_Lid_Walnut", (W, D, WALL), (0, 0, top_z), col_wood, m_walnut, bevel_mm=2.5)
cut_r48 = add_ring("Cut_Ring48", 75.5, 58.5, 8.0, (0, 0, FOOT_H + H - 2.0), col_wood, m_black)
bool_cut(top_lid, cut_r48)
cut_r16 = add_ring("Cut_Ring16", 34.5, 21.5, 8.0, (0, 0, FOOT_H + H - 2.0), col_wood, m_black)
bool_cut(top_lid, cut_r16)

# Sealed horizontal divider (only covers rear acoustic chamber! Front 35 mm optic bay stays OPEN vertically!)
divider = add_box("Sealed_Divider_Plate", (INNER_W, ACOUST_D + BULKHEAD_T, 10.0), (0, (BULKHEAD_Y - BULKHEAD_T * 0.5 + ACOUST_BACK_Y) * 0.5, FOOT_H + DIVIDER_Z), col_wood, m_plywood)
cut_pass = add_cyl("Cut_Cable_Pass", 7.0, 20.0, (0, 58.0, FOOT_H + DIVIDER_Z), (0, 0, 0), col_wood, m_black)
bool_cut(divider, cut_pass)

# Sealed VERTICAL inner bulkhead separating the 35 mm front fiber-optic bay from the speaker chamber!
ch_h = DIVIDER_Z - WALL - 5.0  # 131 mm
ch_zc = FOOT_H + WALL + ch_h * 0.5
add_box("Acoustic_Front_Bulkhead", (INNER_W, BULKHEAD_T, ch_h + 6.0), (0, BULKHEAD_Y, ch_zc), col_wood, m_plywood)

# ---------- 02_Top_Rings_48_16 ----------
add_ring("WS2812B_Ring_48LED_Diffuser", 75.0, 59.0, 4.0, (0, 0, FOOT_H + H - 1.5), col_rings, m_cyan_glow, segs=64)
add_ring("WS2812B_Ring_16LED_Diffuser", 34.0, 22.0, 4.0, (0, 0, FOOT_H + H - 1.5), col_rings, m_cyan_glow, segs=48)
add_cyl("Top_Center_Cap_Walnut", 21.0, 4.0, (0, 0, FOOT_H + H - 1.5), (0, 0, 0), col_rings, m_walnut, verts=48)

# ---------- 03_Acoustic_Chamber (166 x 123 x 131 mm = 2.67 L, sealed & felt-lined!) ----------
add_box("Felt_Front_Bulkhead", (INNER_W - 8, 4.0, ch_h), (0, ACOUST_FRONT_Y + 2.0, ch_zc), col_acoust, m_felt)
add_box("Felt_Back", (INNER_W - 8, 4.0, ch_h), (0, ACOUST_BACK_Y - 2.0, ch_zc), col_acoust, m_felt)
add_box("Felt_Bottom", (INNER_W - 8, ACOUST_D - 8, 4.0), (0, ACOUST_YC, FOOT_H + WALL + 2.0), col_acoust, m_felt)
add_box("Felt_Top_Divider", (INNER_W - 8, ACOUST_D - 8, 4.0), (0, ACOUST_YC, FOOT_H + DIVIDER_Z - 7.0), col_acoust, m_felt)

for label, sx, sgn in (("Speaker_Left_50x50", -INNER_W * 0.5 + 15.0, -1), ("Speaker_Right_50x50", INNER_W * 0.5 - 15.0, 1)):
    add_box(label + "_Frame", (28.0, 50.0, 50.0), (sx, ACOUST_YC, spk_z), col_acoust, m_black, bevel_mm=1.5)
    add_cyl(label + "_Magnet", 17.0, 14.0, (sx - sgn * 10.0, ACOUST_YC, spk_z), (0, 90, 0), col_acoust, m_metal)
    gx = sgn * (W * 0.5 + 0.5)
    add_box(label + "_Grille", (3.0, 74.0, 102.0), (gx, ACOUST_YC, spk_z), col_acoust, m_black, bevel_mm=1.0)

# ---------- 04_Electronics ----------
# Front display bezel + glowing face (GC9A01A 1.28")
add_ring("GC9A01A_Bezel", 25.0, 19.5, 4.0, (0, -D * 0.5 - 0.5, disp_z), col_elec, m_black)
for o in col_elec.objects:
    if o.name == "GC9A01A_Bezel":
        o.rotation_euler = (math.radians(90), 0, 0)
add_cyl("GC9A01A_Glass", 19.4, 2.0, (0, -D * 0.5 + 0.5, disp_z), (90, 0, 0), col_elec, m_screen_face)
for rname, ro, ri in (("GC9A01A_Dial_Outer", 18.2, 17.6), ("GC9A01A_Dial_Inner", 14.4, 13.9)):
    add_ring(rname, ro, ri, 0.8, (0, -D * 0.5 - 0.4, disp_z), col_elec, m_cyan_glow)
    for o in col_elec.objects:
        if o.name == rname:
            o.rotation_euler = (math.radians(90), 0, 0)
add_box("GC9A01A_CO2_Bar", (14.0, 0.8, 2.2), (0, -D * 0.5 - 0.8, disp_z - 7.0), col_elec, m_green_ok)
add_box("GC9A01A_PCB", (38.0, 3.0, 44.0), (0, -D * 0.5 + WALL + 3.0, disp_z), col_elec, m_pcb_blue)

# INMP441 Mic (aligned with pinhole)
mic_pos = (0, -D * 0.5 + WALL + 3.0, disp_z - 39.0)
add_cyl("INMP441_Mic", 7.0, 3.0, mic_pos, (90, 0, 0), col_elec, m_pcb_dark)

# HLK-LD2410 mmWave Radar (front face behind walnut wood, golden patch antennas forward!)
radar_pos = (0, -D * 0.5 + WALL + 4.0, FOOT_H + 170.0)
add_box("HLK_LD2410_Radar_PCB", (35.0, 2.5, 7.0), radar_pos, col_elec, m_pcb_dark)
add_box("LD2410_Antenna_L", (7.0, 1.0, 5.5), (-10.0, -D * 0.5 + WALL + 2.4, FOOT_H + 170.0), col_elec, m_gold)
add_box("LD2410_Antenna_R", (7.0, 1.0, 5.5), (10.0, -D * 0.5 + WALL + 2.4, FOOT_H + 170.0), col_elec, m_gold)

# ESP32-S3-DevKitC-1 N16R8 (mounted on upper electronics deck)
esp_pos = (-32.0, 12.0, FOOT_H + DIVIDER_Z + 12.0)
add_box("ESP32_S3_N16R8", (28.0, 69.0, 12.0), esp_pos, col_elec, m_pcb_dark)
add_box("ESP32_S3_Shield", (18.0, 25.0, 3.5), (-32.0, 0.0, FOOT_H + DIVIDER_Z + 19.5), col_elec, m_metal)

# Dual MAX98357A Amplifiers
amp1_pos = (22.0, 42.0, FOOT_H + DIVIDER_Z + 10.0)
amp2_pos = (50.0, 42.0, FOOT_H + DIVIDER_Z + 10.0)
add_box("MAX98357A_1_Left", (19.0, 18.0, 4.0), amp1_pos, col_elec, m_pcb_purple)
add_box("MAX98357A_2_Right", (19.0, 18.0, 4.0), amp2_pos, col_elec, m_pcb_purple)

# SCD41 CO2/T/RH Sensor (right beside upper RIGHT ventilation slots)
scd_pos = (INNER_W * 0.5 - 12.0, 10.0, FOOT_H + 264.0)
add_box("SCD41_CO2_Sensor", (14.0, 20.0, 8.0), scd_pos, col_elec, m_pcb_blue)
add_box("SCD41_Metal_Can", (10.0, 10.0, 6.5), (INNER_W * 0.5 - 11.0, 10.0, FOOT_H + 264.0), col_elec, m_metal)

# Fiber-Optic WS2812B LED Source Strip (sits horizontally at top/middle of the 35 mm optic bay!)
fiber_led_y = -INNER_D * 0.5 + 22.0   # inside 35 mm bay, 22 mm behind inner front wall
fiber_led_z = FOOT_H + 150.0
add_box("Fiber_Optic_LED_Strip", (110.0, 10.0, 5.0), (0, fiber_led_y, fiber_led_z), col_elec, m_pcb_dark)
# Small glowing LED dots along the strip facing down/front
for lx in (-45, -30, -15, 0, 15, 30, 45):
    add_box(f"Fiber_LED_{lx}", (5.0, 5.0, 2.0), (lx, fiber_led_y, fiber_led_z - 3.0), col_elec, m_cyan_glow)

# 1000 uF 16V Electrolytic Capacitor
add_cyl("Capacitor_1000uF_16V", 5.0, 17.0, (28.0, 14.0, FOOT_H + DIVIDER_Z + 14.0), (0, 0, 0), col_elec, m_cap_body)

# USB-C HM4301 Power Breakout (rear bottom)
hm_pos = (0, D * 0.5 - WALL - 3.0, FOOT_H + 26.0)
add_box("HM4301_USBC", (16.0, 14.0, 9.0), hm_pos, col_elec, m_pcb_green)
add_box("HM4301_Port", (9.0, 7.0, 3.4), (0, D * 0.5 - 2.0, FOOT_H + 26.0), col_elec, m_metal)

# ---------- 05_Fiber_Optic_Stars + Curved Optical Fiber Strands inside the 35 mm bay! ----------
rng = random.Random(42)
led_xs = [-45, -30, -15, 0, 15, 30, 45]
for idx in range(58):
    sx = rng.uniform(-68.0, 68.0)
    sz = rng.uniform(FOOT_H + 24.0, FOOT_H + 142.0)
    r_dot = rng.choice([0.9, 1.1, 1.4])
    mat_dot = m_star_warm if idx % 5 == 0 else m_star_cyan
    add_cyl(f"Fiber_Star_{idx:02d}", r_dot, 1.2, (sx, -D * 0.5 - 0.3, sz), (90, 0, 0), col_stars, mat_dot, verts=12)
    # Draw smooth curved optical fiber strand inside the dedicated 35 mm bay (show every 2nd for clarity)
    if idx % 2 == 0:
        lx = min(led_xs, key=lambda v: abs(v - sx))
        mid_z = (fiber_led_z + sz) * 0.5
        strand_pts = [
            (lx, fiber_led_y, fiber_led_z - 3.0),
            (lx * 0.65 + sx * 0.35, fiber_led_y + 2.0, mid_z + 12.0),
            (sx, -INNER_D * 0.5 + 18.0, sz + 10.0),
            (sx, -INNER_D * 0.5 + 1.0, sz),
        ]
        add_curve_tube(f"Fiber_Strand_{idx:02d}", strand_pts, 0.45, col_stars, m_fiber_strand, smooth=True)

# ---------- 07_Wiring (EVERY SINGLE INDIVIDUAL WIRE, pin-by-pin!) ----------
r_w = 0.50  # realistic thin silicone wire radius (1.0 mm OD)

# Power bus distribution points on the upper electronics deck
bus_5v = (4.0, 32.0, 162.0)
bus_gnd = (-4.0, 32.0, 160.0)

# A. HM4301 USB-C -> Power Bus (2 wires)
add_curve_tube("W_HM4301_5V", [(3, 76, 32), (3, 62, 42), (3, 58, 155), bus_5v], 0.85, col_wires, mw_5v)
add_curve_tube("W_HM4301_GND", [(-3, 76, 32), (-3, 62, 42), (-3, 54, 155), bus_gnd], 0.85, col_wires, mw_gnd)

# B. Bus -> ESP32-S3 (2 wires) + Bus -> 1000 uF Capacitor (2 wires)
add_curve_tube("W_ESP32_5V", [bus_5v, (-10, 30, 163), (-22, 24, 164)], 0.70, col_wires, mw_5v)
add_curve_tube("W_ESP32_GND", [bus_gnd, (-14, 28, 160), (-26, 24, 162)], 0.70, col_wires, mw_gnd)
add_curve_tube("W_CAP_5V", [bus_5v, (18, 22, 162), (27, 15, 164)], 0.65, col_wires, mw_5v)
add_curve_tube("W_CAP_GND", [bus_gnd, (14, 20, 160), (29, 13, 162)], 0.65, col_wires, mw_gnd)

# C. GC9A01A 1.28" Display (7 individual wires: VCC, GND, DC, SDA, SCL, CS, RST)
add_curve_tube("W_DISP_VCC", [(-42, -14, 165), (-48, -48, 194), (-14, -78, disp_z - 12)], r_w, col_wires, mw_3v3)
add_curve_tube("W_DISP_GND", [(-44, -12, 162), (-52, -48, 190), (-11, -78, disp_z - 12)], r_w, col_wires, mw_gnd)
for i, (pin, dy) in enumerate([("DC_GPIO10", -8), ("SDA_GPIO11", -4), ("SCL_GPIO12", 0), ("CS_GPIO13", 4), ("RST_GPIO14", 8)]):
    add_curve_tube(
        f"W_DISP_{pin}",
        [(-45, -8 + i * 2.5, 165), (-42 + i * 3.0, -44, 196 + i * 3.5), (dy * 0.7, -78, disp_z + 4 + (i - 2) * 3.0)],
        r_w,
        col_wires,
        mw_spi,
    )

# D. INMP441 Mic (6 individual wires: VDD, GND, L/R->GND, SCK, WS, SD)
add_curve_tube("W_MIC_VDD", [(-42, -18, 163), (-24, -64, 178), (-5, mic_pos[1], mic_pos[2] - 2)], r_w, col_wires, mw_3v3)
add_curve_tube("W_MIC_GND", [(-44, -18, 160), (-26, -64, 174), (-3, mic_pos[1], mic_pos[2] - 3)], r_w, col_wires, mw_gnd)
add_curve_tube("W_MIC_LR_GND", [(-3, mic_pos[1], mic_pos[2] - 3), (2, mic_pos[1] + 2, mic_pos[2] - 4), (4, mic_pos[1], mic_pos[2] - 1)], 0.40, col_wires, mw_gnd)
for i, pin in enumerate(["SCK_GPIO2", "WS_GPIO3", "SD_GPIO4"]):
    add_curve_tube(
        f"W_MIC_{pin}",
        [(-40 + i * 2.0, 2 + i * 2.0, 164), (-34 + i * 3.0, -42, 172 + i * 2.0), (-2 + i * 2.0, mic_pos[1], mic_pos[2] + 3)],
        r_w,
        col_wires,
        mw_i2s,
    )

# E. SCD41 CO2/T/RH Sensor (4 individual wires: VDD, GND, SDA, SCL)
add_curve_tube("W_SCD_VDD", [(-28, -10, 166), (18, -12, 206), (scd_pos[0] - 8, scd_pos[1] - 6, scd_pos[2])], r_w, col_wires, mw_3v3)
add_curve_tube("W_SCD_GND", [(-28, -6, 162), (22, -10, 202), (scd_pos[0] - 8, scd_pos[1] - 2, scd_pos[2])], r_w, col_wires, mw_gnd)
add_curve_tube("W_SCD_SDA_GPIO16", [(-22, 6, 168), (28, 2, 212), (scd_pos[0] - 6, scd_pos[1] + 2, scd_pos[2])], r_w, col_wires, mw_i2c)
add_curve_tube("W_SCD_SCL_GPIO17", [(-22, 10, 168), (32, 6, 216), (scd_pos[0] - 6, scd_pos[1] + 6, scd_pos[2])], r_w, col_wires, mw_i2c)

# F. HLK-LD2410 mmWave Radar (5 individual wires: VCC 5V, GND, OUT, TX, RX)
add_curve_tube("W_RADAR_5V", [bus_5v, (-6, -24, 164), (-14, -74, 176)], r_w, col_wires, mw_5v)
add_curve_tube("W_RADAR_GND", [bus_gnd, (-10, -24, 160), (-11, -74, 176)], r_w, col_wires, mw_gnd)
for i, pin in enumerate(["OUT_GPIO21", "TX_GPIO38", "RX_GPIO39"]):
    add_curve_tube(
        f"W_RADAR_{pin}",
        [(-34 + i * 2.5, 16 + i * 2.0, 166), (-44 + i * 3.0, -26, 172 + i * 2.0), (-8 + i * 3.5, -74, 176)],
        r_w,
        col_wires,
        mw_uart,
    )

# G. MAX98357A #1 Left (5 wires) + #2 Right (5 wires) — parallel I2S + power
add_curve_tube("W_AMP1_5V", [bus_5v, (14, 38, 164), (16, 42, 162)], r_w, col_wires, mw_5v)
add_curve_tube("W_AMP1_GND", [bus_gnd, (12, 34, 160), (18, 42, 160)], r_w, col_wires, mw_gnd)
add_curve_tube("W_AMP2_5V", [(16, 42, 162), (32, 46, 163), (44, 42, 162)], r_w, col_wires, mw_5v)
add_curve_tube("W_AMP2_GND", [(18, 42, 160), (32, 48, 160), (46, 42, 160)], r_w, col_wires, mw_gnd)
for i, pin in enumerate(["LRC_GPIO6", "BCLK_GPIO7", "DIN_GPIO8"]):
    add_curve_tube(
        f"W_I2S_AMP1_{pin}",
        [(-18, 22 + i * 3.0, 165), (4, 30 + i * 3.0, 165), (20 + i * 2.0, 35, 163)],
        r_w,
        col_wires,
        mw_i2s,
    )
    add_curve_tube(
        f"W_I2S_AMP2_{pin}",
        [(20 + i * 2.0, 35, 163), (36, 33 + i * 2.5, 164), (48 + i * 2.0, 35, 163)],
        r_w,
        col_wires,
        mw_i2s,
    )

# H. Dual Speaker wires (4 individual wires: Left +/- and Right +/- through rear sealed pass-through)
add_curve_tube("W_SPK_L_Plus", [(20, 50, 162), (-2, 57, 152), (-2, 57, 120), (-58, ACOUST_YC + 6, spk_z + 4)], 0.65, col_wires, mw_spk)
add_curve_tube("W_SPK_L_Minus", [(24, 50, 162), (0, 59, 152), (0, 59, 120), (-58, ACOUST_YC + 10, spk_z - 4)], 0.65, col_wires, mw_gnd)
add_curve_tube("W_SPK_R_Plus", [(48, 50, 162), (3, 57, 152), (3, 57, 120), (58, ACOUST_YC + 6, spk_z + 4)], 0.65, col_wires, mw_spk)
add_curve_tube("W_SPK_R_Minus", [(52, 50, 162), (5, 59, 152), (5, 59, 120), (58, ACOUST_YC + 10, spk_z - 4)], 0.65, col_wires, mw_gnd)

# I. Top Dual Rings 16 -> 48 (3 wires up + 3 jumper wires between ring 16 and ring 48 = 6 wires)
add_curve_tube("W_RINGS_5V_Up", [bus_5v, (-6, 62, 228), (-6, 28, 296)], 0.70, col_wires, mw_5v)
add_curve_tube("W_RINGS_GND_Up", [bus_gnd, (-11, 60, 228), (-10, 28, 296)], 0.70, col_wires, mw_gnd)
add_curve_tube("W_RINGS_DATA_GPIO18", [(-18, 38, 166), (-1, 58, 228), (-2, 28, 296)], r_w, col_wires, mw_data)
add_curve_tube("W_RING_16to48_5V", [(-6, 28, 296), (-6, 46, 296), (-6, 64, 296)], 0.60, col_wires, mw_5v)
add_curve_tube("W_RING_16to48_GND", [(-10, 28, 296), (-10, 46, 296), (-10, 64, 296)], 0.60, col_wires, mw_gnd)
add_curve_tube("W_RING_16to48_DATA", [(-2, 28, 296), (-2, 46, 296), (-2, 64, 296)], r_w, col_wires, mw_data)

# J. Fiber-Optic LED Strip (3 wires: 5V, GND, DATA GPIO15)
add_curve_tube("W_FIBER_5V", [bus_5v, (-46, -12, 160), (-46, fiber_led_y, fiber_led_z)], 0.65, col_wires, mw_5v)
add_curve_tube("W_FIBER_GND", [bus_gnd, (-50, -12, 157), (-50, fiber_led_y, fiber_led_z)], 0.65, col_wires, mw_gnd)
add_curve_tube("W_FIBER_DATA_GPIO15", [(-26, -18, 164), (-22, -40, 158), (-22, fiber_led_y, fiber_led_z)], r_w, col_wires, mw_data)

# ---------- 08_Mounts_Fasteners (NO TAPE! Every part mechanically mounted & serviceable!) ----------
# 1. Corner internal wooden cleats (4x) for screw-removable back panel & top lid
for cx in (-INNER_W * 0.5 + 8.0, INNER_W * 0.5 - 8.0):
    add_box(f"Rear_Cleat_{int(cx)}", (14.0, 14.0, ch_h + 120.0), (cx, INNER_D * 0.5 - 8.0, FOOT_H + 152.0), col_mounts, m_plywood)
    for sz in (FOOT_H + 38.0, FOOT_H + 120.0, FOOT_H + 205.0, FOOT_H + 275.0):
        add_cyl(f"Back_Screw_M3_{int(cx)}_{int(sz)}", 2.2, 4.0, (cx, D * 0.5 + 0.5, sz), (90, 0, 0), col_mounts, m_metal, verts=16)

# 2. Dual 50x50 mm Speakers — rubber vibration gaskets + 4x M3 screws per speaker
for side_name, sx, sgn in (("L", -INNER_W * 0.5 + 1.5, -1), ("R", INNER_W * 0.5 - 1.5, 1)):
    add_ring(f"Spk_Gasket_{side_name}", 28.0, 23.0, 3.0, (sx, ACOUST_YC, spk_z), col_mounts, m_rubber, segs=40)
    for o in col_mounts.objects:
        if o.name == f"Spk_Gasket_{side_name}":
            o.rotation_euler = (0, math.radians(90), 0)
    for dy in (-20.0, 20.0):
        for dz in (-20.0, 20.0):
            add_cyl(f"Spk_Screw_M3_{side_name}_{int(dy)}_{int(dz)}", 1.8, 12.0, (sx - sgn * 3.0, ACOUST_YC + dy, spk_z + dz), (0, 90, 0), col_mounts, m_brass, verts=12)

# 3. Rubber sealing grommet in the divider cable pass-through (keeps acoustic chamber airtight!)
add_ring("Divider_Sealing_Grommet", 9.0, 5.0, 12.0, (0, 58.0, FOOT_H + DIVIDER_Z), col_mounts, m_rubber, segs=24)

# 4. USB-C HM4301 internal retention bracket + 2x M2 screws
add_box("HM4301_Clamp_Bracket", (28.0, 6.0, 14.0), (0, D * 0.5 - WALL - 10.5, FOOT_H + 26.0), col_mounts, m_bracket, bevel_mm=0.8)
for bx in (-11.0, 11.0):
    add_cyl(f"HM4301_Screw_M2_{int(bx)}", 1.4, 8.0, (bx, D * 0.5 - WALL - 8.0, FOOT_H + 26.0), (90, 0, 0), col_mounts, m_metal, verts=12)

# 5. ESP32-S3-DevKitC-1 — 4x M2.5 brass hex standoffs (8 mm tall) + screws
for dx in (-11.0, 11.0):
    for dy in (-31.0, 31.0):
        add_cyl(f"ESP32_Standoff_{int(dx)}_{int(dy)}", 2.4, 8.0, (esp_pos[0] + dx, esp_pos[1] + dy, FOOT_H + DIVIDER_Z + 8.0), (0, 0, 0), col_mounts, m_brass, verts=6)
        add_cyl(f"ESP32_Screw_{int(dx)}_{int(dy)}", 1.6, 2.5, (esp_pos[0] + dx, esp_pos[1] + dy, FOOT_H + DIVIDER_Z + 19.0), (0, 0, 0), col_mounts, m_metal, verts=12)

# 6. Dual MAX98357A carrier sled + 4x M2 standoffs
add_box("Amps_Carrier_Sled", (58.0, 26.0, 3.0), (36.0, 42.0, FOOT_H + DIVIDER_Z + 6.5), col_mounts, m_bracket, bevel_mm=0.8)
for ax in (15.0, 29.0, 43.0, 57.0):
    add_cyl(f"Amp_Standoff_{int(ax)}", 1.8, 4.0, (ax, 42.0, FOOT_H + DIVIDER_Z + 8.5), (0, 0, 0), col_mounts, m_brass, verts=6)

# 7. GC9A01A rear retention bridge + 2x M2 screws
add_box("GC9A01A_Retainer_Bar", (56.0, 5.0, 8.0), (0, -D * 0.5 + WALL + 6.0, disp_z), col_mounts, m_bracket, bevel_mm=0.8)
for gx in (-24.0, 24.0):
    add_cyl(f"GC9A01A_Screw_M2_{int(gx)}", 1.5, 10.0, (gx, -D * 0.5 + WALL + 4.0, disp_z), (90, 0, 0), col_mounts, m_brass, verts=12)

# 8. INMP441 acoustic silicone isolation collar + rear clip
add_ring("INMP441_Silicone_Collar", 9.0, 4.0, 5.0, (0, -D * 0.5 + WALL + 2.0, disp_z - 39.0), col_mounts, m_rubber, segs=24)
for o in col_mounts.objects:
    if o.name == "INMP441_Silicone_Collar":
        o.rotation_euler = (math.radians(90), 0, 0)
add_box("INMP441_Clip_Bracket", (22.0, 4.0, 12.0), (0, -D * 0.5 + WALL + 6.0, disp_z - 39.0), col_mounts, m_bracket, bevel_mm=0.6)

# 9. HLK-LD2410 U-shaped cradle + 2x M2 screws holding golden antennas flush behind front wood
add_box("LD2410_Cradle_Base", (46.0, 8.0, 12.0), (0, -D * 0.5 + WALL + 5.0, FOOT_H + 170.0), col_mounts, m_bracket, bevel_mm=0.8)
for lx in (-20.0, 20.0):
    add_cyl(f"LD2410_Screw_M2_{int(lx)}", 1.4, 9.0, (lx, -D * 0.5 + WALL + 3.0, FOOT_H + 170.0), (90, 0, 0), col_mounts, m_brass, verts=12)

# 10. SCD41 side L-bracket + thermal baffle separating it from warm ESP32/amps
add_box("SCD41_L_Bracket", (18.0, 28.0, 4.0), (INNER_W * 0.5 - 10.0, 10.0, FOOT_H + 258.0), col_mounts, m_bracket, bevel_mm=0.6)
add_box("SCD41_Thermal_Baffle", (36.0, 44.0, 3.0), (INNER_W * 0.5 - 20.0, 10.0, FOOT_H + 245.0), col_mounts, m_plywood)

# 11. Fiber-Optic LED Strip mounting brackets + 3x soft bundle strain-relief collars
for fx in (-58.0, 58.0):
    add_box(f"Fiber_Bar_Bracket_{int(fx)}", (8.0, 14.0, 10.0), (fx, fiber_led_y, fiber_led_z), col_mounts, m_bracket, bevel_mm=0.8)
for bx in (-36.0, 0.0, 36.0):
    add_ring(f"Fiber_Bundle_Collar_{int(bx)}", 7.0, 4.5, 6.0, (bx, fiber_led_y, fiber_led_z - 22.0), col_mounts, m_rubber, segs=20)

# 12. Power Distribution Terminal Blocks (+5V / GND WAGO-style screw buses) + Cable P-Clips
add_box("Power_Bus_5V_Block", (24.0, 10.0, 9.0), (bus_5v[0], bus_5v[1], bus_5v[2] - 2.0), col_mounts, m_terminal, bevel_mm=0.6)
add_box("Power_Bus_GND_Block", (24.0, 10.0, 9.0), (bus_gnd[0], bus_gnd[1] - 12.0, bus_gnd[2] - 2.0), col_mounts, m_black, bevel_mm=0.6)
for cz in (FOOT_H + 80.0, FOOT_H + 190.0, FOOT_H + 250.0):
    add_ring(f"Cable_PClip_{int(cz)}", 6.0, 3.8, 5.0, (0, 62.0, cz), col_mounts, m_bracket, segs=16)

# ---------- 06_Studio_Scene ----------
bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
floor = bpy.context.active_object
floor.name = "Studio_Floor"
floor.data.materials.append(mat_solid("Desk_Stone", (0.76, 0.72, 0.66, 1.0), roughness=0.72))
link_to_col(floor, col_studio)

world = bpy.data.worlds.new("Studio_World")
scene.world = world
bg = world.node_tree.nodes.get("Background")
bg.inputs["Color"].default_value = (0.18, 0.16, 0.14, 1.0)
bg.inputs["Strength"].default_value = 0.8


def add_area_light(name, loc, target, energy, size, color=(1, 1, 1)):
    ld = bpy.data.lights.new(name, type='AREA')
    ld.energy = energy
    ld.size = size
    ld.color = color
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    direction = Vector(target) - Vector(loc)
    lo.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    col_studio.objects.link(lo)


add_area_light("Key_Light", (-0.55, -0.65, 0.75), (0, 0, 0.15), 45.0, 0.6, (1.0, 0.94, 0.85))
add_area_light("Fill_Light", (0.65, -0.45, 0.50), (0, 0, 0.15), 22.0, 0.7, (0.85, 0.92, 1.0))
add_area_light("Rim_Light", (0.20, 0.65, 0.55), (0, 0, 0.18), 30.0, 0.5, (0.75, 0.90, 1.0))

cam_data = bpy.data.cameras.new("Hero_Camera")
cam_data.lens = 50.0
cam_obj = bpy.data.objects.new("Hero_Camera", cam_data)
cam_obj.location = (0.38, -0.46, 0.36)
direction = Vector((0.0, 0.0, 0.165)) - cam_obj.location
cam_obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
col_studio.objects.link(cam_obj)
scene.camera = cam_obj

# Save .blend file
bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH)
print("SAVED_BLEND:", BLEND_PATH)

scene.render.engine = 'BLENDER_EEVEE'
scene.render.resolution_x = 1200
scene.render.resolution_y = 900
scene.render.filepath = PREVIEW_PATH
bpy.ops.render.render(write_still=True)
print("RENDERED_PREVIEW:", PREVIEW_PATH)

# Cutaway interior render showing the 35 mm front fiber-optic bay, strands, wiring & sealed acoustic chamber!
for obj in col_wood.objects:
    if obj.name in ("Front_Panel", "Right_Panel", "Top_Lid_Walnut"):
        obj.hide_render = True
for obj in col_acoust.objects:
    if obj.name == "Speaker_Right_50x50_Grille":
        obj.hide_render = True
scene.render.filepath = INTERIOR_PREVIEW_PATH
bpy.ops.render.render(write_still=True)
print("RENDERED_INTERIOR:", INTERIOR_PREVIEW_PATH)

for obj in col_wood.objects:
    obj.hide_render = False
for obj in col_acoust.objects:
    obj.hide_render = False
bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH)
print("DONE")
