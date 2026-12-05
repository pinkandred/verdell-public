extends SceneTree
## Verdell playtest probe (Godot 2D Gameplay Engineer).
##
## Loads one scene, drives named input actions from a list of steps, and records what the game actually did:
## every physics frame of the player (position, velocity, grounded), events (input, jump start, apex, landing,
## leaving ground, teleport/respawn, watched-state changes, collision surfaces switching on and off), surface
## safety (a surface switched on inside the player, or switched off under the player), the camera's visible rect,
## exported tunables, input actions, collision geometry, and real rendered frames when a display is available.
##
## Run: godot --path <project> [--headless] --fixed-fps <fps> -s <this file> -- <config.json>
## The config names the scene, the player, watches and steps; the result is <out>/telemetry.json.
## Nothing here changes the project: the scene is loaded and played as it is.

var cfg: Dictionary = {}
var out_dir := ""
var fps := 60
var render := false
var viewport: SubViewport
var scene_root: Node
var player: CharacterBody2D
var frames: Array = []
var events: Array = []
var shots: Dictionary = {}
var tick := 0
var held: Dictionary = {}
var release_next: Array = []
var watches: Array = []
var watch_values: Dictionary = {}
var bodies: Array = []
var body_active: Dictionary = {}
var was_floor := false
var last_vy := 0.0
var last_pos := Vector2.ZERO
var floor_collider := 0
var steps: Array = []
var step_index := -1
var step_ticks_left := 0
var step_until: Expression
var step_until_text := ""
var step_fresh := false
var started := false
var finished := false
var pending_shots: Array = []
var video_every := 0
var video_count := 0
var last_camera := Rect2()
var capturing := 0


func _init() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("PLAYTEST_ERROR no config path")
		quit(2)
		return
	var text := FileAccess.get_file_as_string(args[0])
	var parsed = JSON.parse_string(text)
	if typeof(parsed) != TYPE_DICTIONARY:
		printerr("PLAYTEST_ERROR config is not a JSON object")
		quit(2)
		return
	cfg = parsed
	out_dir = str(cfg.get("out", ""))
	fps = int(cfg.get("physics_fps", 60))
	render = bool(cfg.get("render", false)) and DisplayServer.get_name() != "headless"
	Engine.physics_ticks_per_second = fps
	Engine.max_physics_steps_per_frame = 8
	video_every = int(cfg.get("video_every", 0)) if render else 0
	steps = cfg.get("steps", [])
	call_deferred("_start")


func _start() -> void:
	var scene_path := str(cfg.get("scene", ProjectSettings.get_setting("application/run/main_scene", "")))
	var packed = load(scene_path)
	if packed == null:
		_fail("scene %s did not load" % scene_path)
		return
	viewport = SubViewport.new()
	viewport.name = "VerdellPlaytest"
	viewport.size = Vector2i(int(ProjectSettings.get_setting("display/window/size/viewport_width", 1152)),
		int(ProjectSettings.get_setting("display/window/size/viewport_height", 648)))
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(viewport)
	scene_root = packed.instantiate()
	viewport.add_child(scene_root)
	await physics_frame
	await physics_frame
	player = _find_player()
	if player == null:
		_fail("no CharacterBody2D player found (config player: %s)" % str(cfg.get("player", "")))
		return
	for label in cfg.get("watch", {}):
		var spec := str(cfg["watch"][label])
		var node_path := spec.get_slice(":", 0)
		var prop := spec.get_slice(":", 1)
		var node := scene_root.get_node_or_null(node_path) if node_path != "." else scene_root
		if node == null:
			events.append({"t": 0.0, "type": "watch_missing", "label": label, "spec": spec})
			continue
		watches.append([label, node, prop])
	_refresh_bodies()
	var inventory := {"tunables": _tunables(), "inputs": _inputs(), "collision": _collision(),
		"camera": _camera_info(), "player": str(scene_root.get_path_to(player)),
		"player_shapes": _shapes_of(player), "physics_fps": fps, "rendered": render,
		"display": DisplayServer.get_name(), "viewport": [viewport.size.x, viewport.size.y],
		"gravity": ProjectSettings.get_setting("physics/2d/default_gravity", 980.0)}
	events.append({"t": 0.0, "type": "start", "position": [player.global_position.x, player.global_position.y]})
	cfg["inventory"] = inventory
	was_floor = player.is_on_floor()
	last_pos = player.global_position
	last_vy = player.velocity.y
	for w in watches:
		watch_values[w[0]] = _value(w[1].get(w[2]))
	cfg["watch_start"] = watch_values.duplicate()
	started = true
	_next_step()


func _physics_process(_delta: float) -> bool:
	if not started or finished:
		return false
	_record()
	for action in release_next:
		_send(action, false)
		held.erase(action)
		events.append({"t": _t() + 1.0 / float(fps), "type": "release", "action": action})
	release_next.clear()
	_advance()
	tick += 1
	return false


func _process(_delta: float) -> bool:
	# MainLoop callbacks must return a bool at once: a coroutine here would read as "quit". Captures run on their own.
	if not started:
		return false
	var video := render and video_every > 0 and tick % video_every == 0 and not finished
	if render and (not pending_shots.is_empty() or video):
		var names := pending_shots.duplicate()
		pending_shots.clear()
		_capture(names, video)
	elif not render and not pending_shots.is_empty():
		for shot_name in pending_shots:
			events.append({"t": _t(), "type": "shot_unavailable", "name": shot_name,
				"reason": "no rendering display (headless)"})
		pending_shots.clear()
	return false


func _capture(names: Array, video: bool) -> void:
	capturing += 1
	await RenderingServer.frame_post_draw
	var image := viewport.get_texture().get_image()
	if image != null:
		for shot_name in names:
			var path := "%s/%s.png" % [out_dir, shot_name]
			image.save_png(path)
			shots[shot_name] = path
			events.append({"t": _t(), "type": "shot", "name": shot_name, "path": path, "camera": _camera_rect_array()})
		if video:
			DirAccess.make_dir_recursive_absolute(out_dir + "/video")
			image.save_jpg("%s/video/%05d.jpg" % [out_dir, video_count], 0.9)
			video_count += 1
	capturing -= 1


# ── steps ────────────────────────────────────────────────────────────────────
func _advance() -> void:
	if step_index >= steps.size():
		return
	if step_until != null and not step_fresh:
		var result = step_until.execute([player.global_position.x, player.global_position.y, player.velocity.x,
			player.velocity.y, player.is_on_floor(), _t(), watch_values], null, false)
		if not step_until.has_execute_failed() and bool(result):
			events.append({"t": _t(), "type": "until_met", "step": step_index, "until": step_until_text})
			_next_step()
			return
	step_fresh = false
	step_ticks_left -= 1
	if step_ticks_left <= 0:
		if step_until != null:
			events.append({"t": _t(), "type": "until_timeout", "step": step_index, "until": step_until_text})
		_next_step()


func _next_step() -> void:
	step_index += 1
	step_until = null
	step_until_text = ""
	step_fresh = true
	if step_index >= steps.size():
		_finish()
		return
	var step: Dictionary = steps[step_index]
	if step.has("label"):
		events.append({"t": _t(), "type": "step", "index": step_index, "label": str(step["label"])})
	if step.has("hold"):
		var wanted: Array = step["hold"] if typeof(step["hold"]) == TYPE_ARRAY else [step["hold"]]
		for action in held.keys():
			if not wanted.has(action):
				_release(action)
		for action in wanted:
			if not held.has(action):
				_press(str(action))
	for action in _list(step.get("press", [])):
		_press(action)
	for action in _list(step.get("release", [])):
		_release(action)
	for action in _list(step.get("tap", [])):
		_press(action)
		release_next.append(action)
	if step.has("teleport"):
		player.global_position = Vector2(float(step["teleport"][0]), float(step["teleport"][1]))
		player.velocity = Vector2.ZERO
		events.append({"t": _t(), "type": "teleport_step", "position": step["teleport"]})
	if step.has("set"):
		for key in step["set"]:
			var node := scene_root.get_node_or_null(str(key).get_slice(":", 0)) if str(key).get_slice(":", 0) != "." else scene_root
			if node != null:
				node.set(str(key).get_slice(":", 1), step["set"][key])
				events.append({"t": _t(), "type": "set", "target": str(key), "value": _value(step["set"][key])})
	if step.has("call"):
		var spec := str(step["call"])
		var node := scene_root.get_node_or_null(spec.get_slice(":", 0)) if spec.get_slice(":", 0) != "." else scene_root
		if node != null and node.has_method(spec.get_slice(":", 1)):
			node.call(spec.get_slice(":", 1))
			events.append({"t": _t(), "type": "call", "target": spec})
		else:
			events.append({"t": _t(), "type": "call_missing", "target": spec})
	if step.has("shot"):
		pending_shots.append(str(step["shot"]))
	var seconds := float(step.get("for", step.get("max", 0.0)))
	step_ticks_left = maxi(1, int(round(seconds * fps))) if seconds > 0.0 else 0
	if step.has("until"):
		step_until_text = str(step["until"])
		step_until = Expression.new()
		if step_until.parse(step_until_text, ["x", "y", "vx", "vy", "grounded", "t", "w"]) != OK:
			events.append({"t": _t(), "type": "until_invalid", "until": step_until_text, "error": step_until.get_error_text()})
			step_until = null
		if step_ticks_left == 0:
			step_ticks_left = 10 * fps
	if step_ticks_left == 0 and step_until == null:
		_next_step()


func _press(action: String) -> void:
	if held.has(action) and not release_next.has(action):
		return
	if not InputMap.has_action(action):
		events.append({"t": _t(), "type": "input_missing", "action": action})
		return
	_send(action, true)
	held[action] = true
	events.append({"t": _t() + 1.0 / float(fps), "type": "press", "action": action})


func _release(action: String) -> void:
	if held.has(action):
		_send(action, false)
		held.erase(action)
		events.append({"t": _t() + 1.0 / float(fps), "type": "release", "action": action})


## Input goes through the event queue, like a real key: it is flushed before the next physics tick, so the game sees
## a press on that tick (and is_action_just_pressed is true there). The event's time is the tick the game sees it.
func _send(action: String, pressed: bool) -> void:
	var event := InputEventAction.new()
	event.action = action
	event.pressed = pressed
	event.strength = 1.0 if pressed else 0.0
	Input.parse_input_event(event)


# ── recording ────────────────────────────────────────────────────────────────
func _record() -> void:
	var p := player.global_position
	var v := player.velocity
	var on_floor := player.is_on_floor()
	var t := _t()
	frames.append([snappedf(t, 0.0001), snappedf(p.x, 0.01), snappedf(p.y, 0.01), snappedf(v.x, 0.01),
		snappedf(v.y, 0.01), 1 if on_floor else 0])
	if p.distance_to(last_pos) > maxf(120.0, (absf(v.x) + absf(last_vy) + 600.0) / float(fps) * 4.0):
		events.append({"t": t, "type": "teleport", "from": [last_pos.x, last_pos.y], "to": [p.x, p.y]})
	elif was_floor and not on_floor:
		events.append({"t": t, "type": "jump_start" if v.y < -1.0 else "leave_ground", "position": [p.x, p.y],
			"velocity": [v.x, v.y]})
	elif not on_floor and v.y < last_vy - 100.0:
		events.append({"t": t, "type": "jump_start", "position": [p.x, p.y], "velocity": [v.x, v.y], "airborne": true})
	if not on_floor and last_vy < 0.0 and v.y >= 0.0:
		events.append({"t": t, "type": "apex", "position": [p.x, p.y]})
	if on_floor and not was_floor:
		events.append({"t": t, "type": "land", "position": [p.x, p.y], "velocity": [v.x, last_vy], "on": _floor_name()})
	for w in watches:
		var value = _value(w[1].get(w[2]))
		if value != watch_values.get(w[0]):
			events.append({"t": t, "type": "watch", "label": w[0], "from": watch_values.get(w[0]), "to": value})
			watch_values[w[0]] = value
	if tick % 30 == 0:
		_refresh_bodies()
	var previous_floor := floor_collider
	for body in bodies:
		if not is_instance_valid(body):
			continue
		var active := _active(body)
		var id: int = body.get_instance_id()
		if active != body_active.get(id, active):
			var name := str(scene_root.get_path_to(body))
			events.append({"t": t, "type": "surface_on" if active else "surface_off", "body": name})
			if active:
				var depth := _overlap_depth(body)
				if depth > 1.0:
					events.append({"t": t, "type": "unsafe_surface_on_inside_player", "body": name, "depth": depth,
						"position": [p.x, p.y]})
			elif previous_floor == id:
				events.append({"t": t, "type": "unsafe_surface_off_under_player", "body": name, "position": [p.x, p.y]})
			elif not on_floor and _above(body):
				events.append({"t": t, "type": "surface_off_while_airborne_above", "body": name, "position": [p.x, p.y]})
		body_active[id] = active
	floor_collider = 0
	if on_floor:
		for i in player.get_slide_collision_count():
			var c := player.get_slide_collision(i)
			if c.get_normal().y < -0.7 and c.get_collider() != null:
				floor_collider = c.get_collider().get_instance_id()
	var cam := _camera_rect()
	if cam.size != Vector2.ZERO and (cam.position.distance_to(last_camera.position) > 0.5 or cam.size != last_camera.size):
		events.append({"t": t, "type": "camera", "rect": _rect_array(cam)})
		last_camera = cam
	was_floor = on_floor
	last_vy = v.y
	last_pos = p


func _floor_name() -> String:
	for i in player.get_slide_collision_count():
		var c := player.get_slide_collision(i)
		if c.get_normal().y < -0.7 and c.get_collider() is Node:
			return str(scene_root.get_path_to(c.get_collider()))
	return ""


func _finish() -> void:
	if finished:
		return
	finished = true
	for action in held.keys():
		_send(action, false)
	events.append({"t": _t(), "type": "end", "position": [player.global_position.x, player.global_position.y]})
	# Let a pending capture land before writing.
	for i in 4:
		await process_frame
	while capturing > 0:
		await process_frame
	var result := {"config": cfg, "inventory": cfg.get("inventory", {}), "frames": frames, "events": events,
		"watch_start": cfg.get("watch_start", {}),
		"shots": shots, "video_frames": video_count, "watch_final": watch_values,
		"frame_columns": ["t", "x", "y", "vx", "vy", "floor"]}
	cfg.erase("inventory")
	cfg.erase("watch_start")
	var file := FileAccess.open(out_dir + "/telemetry.json", FileAccess.WRITE)
	file.store_string(JSON.stringify(result))
	file.close()
	print("PLAYTEST_DONE %s" % (out_dir + "/telemetry.json"))
	quit(0)


func _fail(message: String) -> void:
	printerr("PLAYTEST_ERROR " + message)
	var file := FileAccess.open(out_dir + "/telemetry.json", FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify({"error": message, "events": events}))
		file.close()
	quit(3)


# ── inspection ───────────────────────────────────────────────────────────────
func _find_player() -> CharacterBody2D:
	var wanted := str(cfg.get("player", ""))
	if wanted != "":
		var node := scene_root.get_node_or_null(wanted)
		return node as CharacterBody2D
	return _first_character(scene_root)


func _first_character(node: Node) -> CharacterBody2D:
	if node is CharacterBody2D:
		return node
	for child in node.get_children():
		var found := _first_character(child)
		if found != null:
			return found
	return null


func _tunables() -> Dictionary:
	var result := {}
	var nodes: Array = [scene_root]
	var index := 0
	while index < nodes.size() and result.size() < 24:
		var node: Node = nodes[index]
		index += 1
		for child in node.get_children():
			nodes.append(child)
		if node.get_script() == null or node == viewport:
			continue
		var values := {}
		for prop in node.get_property_list():
			var usage := int(prop["usage"])
			if usage & PROPERTY_USAGE_SCRIPT_VARIABLE and usage & PROPERTY_USAGE_EDITOR:
				var value = node.get(prop["name"])
				if typeof(value) in [TYPE_FLOAT, TYPE_INT, TYPE_BOOL, TYPE_STRING, TYPE_VECTOR2, TYPE_RECT2]:
					values[prop["name"]] = _value(value)
		if not values.is_empty():
			result[str(scene_root.get_path_to(node))] = values
	return result


func _inputs() -> Dictionary:
	var result := {}
	for action in InputMap.get_actions():
		if str(action).begins_with("ui_"):
			continue
		result[str(action)] = InputMap.action_get_events(action).size()
	return result


func _collision() -> Array:
	var result := []
	for body in bodies:
		result.append({"body": str(scene_root.get_path_to(body)), "class": body.get_class(),
			"layer": body.collision_layer, "mask": body.collision_mask, "active": _active(body), "shapes": _shapes_of(body)})
	return result


func _shapes_of(body: CollisionObject2D) -> Array:
	var result := []
	for child in body.get_children():
		if child is CollisionShape2D and child.shape != null:
			var local: Rect2 = child.shape.get_rect()
			var box: Rect2 = child.global_transform * local
			result.append({"node": str(child.name), "type": child.shape.get_class(), "rect": _rect_array(box),
				"disabled": child.disabled, "one_way": child.one_way_collision})
		elif child is CollisionPolygon2D:
			var points := PackedVector2Array()
			for point in child.polygon:
				points.append(child.global_transform * point)
			var bounds := Rect2(points[0], Vector2.ZERO) if points.size() > 0 else Rect2()
			for point in points:
				bounds = bounds.expand(point)
			result.append({"node": str(child.name), "type": "CollisionPolygon2D", "rect": _rect_array(bounds),
				"disabled": child.disabled, "points": points.size()})
	return result


func _refresh_bodies() -> void:
	var found: Array = []
	_collect_bodies(scene_root, found)
	for body in found:
		if not body_active.has(body.get_instance_id()):
			body_active[body.get_instance_id()] = _active(body)
	bodies = found


func _collect_bodies(node: Node, found: Array) -> void:
	if node is CollisionObject2D and node != player:
		found.append(node)
	for child in node.get_children():
		_collect_bodies(child, found)


func _active(body: CollisionObject2D) -> bool:
	if body.collision_layer & player.collision_mask == 0:
		return false
	for child in body.get_children():
		if (child is CollisionShape2D or child is CollisionPolygon2D) and not child.disabled:
			return true
	return false


func _overlap_depth(body: CollisionObject2D) -> float:
	var space := player.get_world_2d().direct_space_state
	var deepest := 0.0
	for child in player.get_children():
		if not (child is CollisionShape2D) or child.disabled or child.shape == null:
			continue
		var query := PhysicsShapeQueryParameters2D.new()
		query.shape = child.shape
		query.transform = child.global_transform
		query.collision_mask = body.collision_layer
		query.exclude = [player.get_rid()]
		var pairs := space.collide_shape(query, 16)
		for i in range(0, pairs.size() - 1, 2):
			deepest = maxf(deepest, pairs[i].distance_to(pairs[i + 1]))
	return deepest


func _above(body: CollisionObject2D) -> bool:
	for shape in _shapes_of(body):
		var r: Array = shape["rect"]
		if player.global_position.x >= r[0] and player.global_position.x <= r[0] + r[2] and player.global_position.y <= r[1] + 2.0:
			return true
	return false


func _camera_info() -> Dictionary:
	var camera := viewport.get_camera_2d()
	if camera == null:
		return {"camera": false, "visible": _rect_array(Rect2(Vector2.ZERO, Vector2(viewport.size)))}
	return {"camera": str(camera.name), "zoom": [camera.zoom.x, camera.zoom.y],
		"smoothing": camera.position_smoothing_enabled, "drag": [camera.drag_horizontal_enabled, camera.drag_vertical_enabled],
		"limits": [camera.limit_left, camera.limit_top, camera.limit_right, camera.limit_bottom],
		"visible": _camera_rect_array()}


func _camera_rect() -> Rect2:
	var camera := viewport.get_camera_2d()
	if camera == null:
		return Rect2(Vector2.ZERO, Vector2(viewport.size))
	var size := Vector2(viewport.size) / camera.zoom
	return Rect2(camera.get_screen_center_position() - size / 2.0, size)


func _camera_rect_array() -> Array:
	return _rect_array(_camera_rect())


# ── helpers ──────────────────────────────────────────────────────────────────
func _t() -> float:
	return float(tick) / float(fps)


func _list(value) -> Array:
	if typeof(value) == TYPE_ARRAY:
		return value
	if str(value) == "":
		return []
	return [str(value)]


func _rect_array(r: Rect2) -> Array:
	return [snappedf(r.position.x, 0.01), snappedf(r.position.y, 0.01), snappedf(r.size.x, 0.01), snappedf(r.size.y, 0.01)]


func _value(value):
	match typeof(value):
		TYPE_VECTOR2:
			return [value.x, value.y]
		TYPE_RECT2:
			return _rect_array(value)
		TYPE_FLOAT, TYPE_INT, TYPE_BOOL, TYPE_STRING, TYPE_STRING_NAME, TYPE_NIL:
			return value if typeof(value) != TYPE_STRING_NAME else str(value)
	return str(value)
