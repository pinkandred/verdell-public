# Runs inside the Unreal editor (through its Python tool). Reads the open level; changes and saves nothing.
# Verdell puts a line "ARGS = {...}" in front: route (list of [x, y, z] waypoints), cameras (names), out (file path).
import json
import math

import unreal

ARGS = globals().get("ARGS") or {}
PLAYER_RADIUS, PLAYER_HALF = 30.0, 80.0
BOOM, RISE, FOV, ASPECT = 350.0, 90.0, 75.0, 16 / 9

editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
world = editor.get_editor_world()
actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()


def xyz(v):
    return [round(v.x, 1), round(v.y, 1), round(v.z, 1)]


def trace(start, end, ignore):
    return unreal.SystemLibrary.line_trace_single(world, start, end, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, True,
                                                  ignore, unreal.DrawDebugTrace.NONE, True)


def hit_actor(hit):
    values = hit.to_tuple()
    return next((v for v in values if isinstance(v, unreal.Actor)), None)


def hit_point(hit):
    return hit.to_tuple()[5]  # impact point


out_actors, placed = [], []
for actor in actors:
    if isinstance(actor, unreal.CameraActor):
        continue  # its mesh is only the editor's picture of a camera
    components = actor.get_components_by_class(unreal.StaticMeshComponent)
    meshes = [c for c in components if c.static_mesh]
    if not meshes:
        continue
    centre, extent = actor.get_actor_bounds(False)
    assets = []
    for c in meshes:
        assets.append(c.static_mesh.get_path_name())
        assets += [m.get_path_name() for m in c.get_materials() if m]
    # The lowest gap under the footprint: the centre and four points half way out. One point resting is enough.
    gaps = []
    bottom = centre.z - extent.z
    for dx, dy in ((0, 0), (0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5)):
        top = unreal.Vector(centre.x + dx * extent.x, centre.y + dy * extent.y, bottom + 5.0)
        hit = trace(top, unreal.Vector(top.x, top.y, bottom - 5000.0), [actor])
        if hit:
            gaps.append(bottom - hit_point(hit).z)
    out_actors.append({
        "name": actor.get_actor_label(), "location": xyz(actor.get_actor_location()),
        "height_cm": round(extent.z * 2, 1), "tags": [str(t) for t in actor.tags], "assets": sorted(set(assets)),
        # Ground planes, cliffs and sky domes are what things rest on, not things that rest.
        "grounded": max(extent.x, extent.y) < 3000,
        "ground_gap_cm": round(max(0.0, min(gaps)), 1) if gaps else None})
    placed.append((actor, centre, extent))

route = [unreal.Vector(*p) for p in ARGS.get("route") or []]
legs = []
for i, (a, b) in enumerate(zip(route, route[1:])):
    lift = unreal.Vector(0, 0, PLAYER_HALF + 25)
    hit = unreal.SystemLibrary.capsule_trace_single(
        world, a + lift, b + lift, PLAYER_RADIUS, PLAYER_HALF, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [],
        unreal.DrawDebugTrace.NONE, True)
    leg = {"from": f"waypoint {i + 1}", "to": f"waypoint {i + 2}", "ok": not hit}
    if hit:
        other = hit_actor(hit)
        leg.update(at=xyz(hit_point(hit)), by=other.get_actor_label() if other else "")
    legs.append(leg)

# What fills the frame between a follow camera and the player, sampled along the route.
share = []
for i, point in enumerate(route):
    ahead = route[min(i + 1, len(route) - 1)] - route[max(i - 1, 0)]
    length = math.hypot(ahead.x, ahead.y) or 1.0
    forward = unreal.Vector(ahead.x / length, ahead.y / length, 0)
    right = unreal.Vector(-forward.y, forward.x, 0)
    eye = point - forward * BOOM + unreal.Vector(0, 0, PLAYER_HALF + RISE)
    half = math.tan(math.radians(FOV / 2))
    seen = {}
    columns, rows = 24, 14
    for c in range(columns):
        for r in range(rows):
            u = (c + 0.5) / columns * 2 - 1
            v = 1 - (r + 0.5) / rows * 2
            ray = forward + right * (u * half) + unreal.Vector(0, 0, v * half / ASPECT)
            hit = trace(eye, eye + ray * BOOM, [])  # only what is nearer than the player
            other = hit_actor(hit) if hit else None
            if other and v > -0.5:  # the ground at the bottom of the frame is the floor, not an obstruction
                name = other.get_actor_label()
                seen[name] = seen.get(name, 0) + 1
    name, count = max(seen.items(), key=lambda kv: kv[1], default=("", 0))
    share.append({"point": i + 1, "actor": name, "share": count / (columns * rows)})

cameras = [a for a in actors if isinstance(a, unreal.CameraActor)]
visible = {}
for camera in cameras:
    label = camera.get_actor_label()
    if ARGS.get("cameras") and label not in ARGS["cameras"]:
        continue
    origin = camera.get_actor_location()
    forward = camera.get_actor_forward_vector()
    fov = camera.camera_component.get_editor_property("field_of_view")
    half = math.radians(fov / 2) * 1.2  # a margin: it is safer to list too much than too little
    names = []
    for actor, centre, extent in placed:
        to = centre - origin
        distance = to.length() or 1.0
        reach = math.atan2(unreal.Vector(extent.x, extent.y, extent.z).length(), distance)
        angle = math.acos(max(-1.0, min(1.0, (to.x * forward.x + to.y * forward.y + to.z * forward.z) / distance)))
        if distance < reach or angle - reach <= half:
            names.append(actor.get_actor_label())
    visible[label] = names

snapshot = {"level": world.get_path_name(), "actors": out_actors, "route": legs, "frame_share": share,
            "cameras": [c.get_actor_label() for c in cameras], "shot_visible": visible}
with open(ARGS["out"], "w", encoding="utf-8") as handle:
    json.dump(snapshot, handle)
print(f"read {len(out_actors)} objects, {len(legs)} legs, {len(visible)} cameras")
