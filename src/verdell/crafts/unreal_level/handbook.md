# Unreal Level Builder handbook

## Map and object table

The approved map and its table are the Level Contract. Every object has a cell, a size and a role. The table is the source of truth. No map or table: stop and ask for them.

## Blockout

Simple geometry only: rails, stairs, ground, walls. Anything complex (buildings, creatures, hero props) is an image-to-3D model, never agent-built.

## Keyframe paintover gate

Place the fixed cameras the map names, save them as CameraActors with those names, and shoot them. Run the licensing guard on every shot. Only shots that pass may go to an image generator for a paintover. Then stop: verdell_studio_craft action paintover_gate asks the director. Nothing past this point without their go.

## Asset list

From the approved paintover: every asset, who makes it (image-to-3D, agent or engine) and its concept prompt rules (A-pose or front view on plain white, accessories separate).

## Swap-in

Approved models replace blockout pieces, scaled to the table. Duplicate materials only; originals stay untouched. Pull saturation to the locked look. No spend without an A-grade concept and the director's leave.

## Look pass

Copy lighting, fog, post and sky from the closest A-graded level first, then tune. Keep to the light and colour rules in Canon.

## Grade loop

Re-shoot every fixed camera each pass, plus the overhead. At most 5 fixes a pass. The next pass starts from the grade, not from your opinion.

## Checks

Action level_check with `route` (waypoints in cm), `cameras` (the names the map gives) and `table` (name or tag to height in cm). It reads the open level without changing it and checks: no floating objects (tag `floats` for what Canon leaves hanging), route walkable at the player's size, nothing filling the gameplay camera, scale against the table, every fixed camera saved. The licensing guard is run for each shot with action licence_check.

## The editor

Open it with action editor_open: it starts only through the project's launcher and is yours until you close it. An editor somebody else opened is never closed or killed. Save your own work before editor_close; closing never saves. Never use AutomationLibrary.take_high_res_screenshot (it can hang the editor); pilot a camera and use HighResShot. Never duplicate a map in the editor and load it.

## Handoff

Overhead and every fixed camera, named as the map names them; check results with failing positions; what changed; what was not done and why. No grade of your own.
