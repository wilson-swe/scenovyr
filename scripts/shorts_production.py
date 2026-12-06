"""Cohesive Shorts production adapter. Importing this module needs only stdlib."""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import math
from pathlib import Path
import sys

# Support both package imports and Blender --python execution without cache files.
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.shorts_core import PROFILES, apply_profile, narration_events, validate_events
from scripts.shorts_camera import PRESET_Z_FRACTIONS, SafeZone, create_tracking_camera
from scripts.shorts_overlay import Rect, Style, create_overlays, plan_overlays

SHOT_FRAMES = (1, 31, 61)
SUBJECT_SAFE = SafeZone(.20, .70, .34, .73)
EVENT_FIELDS = {"kind", "text", "start", "end", "style", "position", "target",
                "anchor", "timing_source", "provenance"}


def local_path(value):
    """Relative, nonsensitive worktree paths only; follow symlinks before checking."""
    path = Path(value)
    if path.is_absolute() or any(p == ".." or p.startswith(".") for p in path.parts):
        raise ValueError("paths must be relative, non-hidden worktree paths without '..'")
    resolved = (ROOT / path).resolve()
    try:
        relative = resolved.relative_to(ROOT)
    except ValueError:
        raise ValueError("path escapes the worktree") from None
    if any(part.startswith(".") for part in relative.parts):
        raise ValueError("paths must not resolve to hidden worktree files")
    if resolved == ROOT:
        raise ValueError("path must name a file or new output directory")
    return resolved


def reserve_output(value):
    """Exclusive mkdir: never reuse or overwrite an output directory."""
    path = local_path(value)
    path.mkdir(parents=True, exist_ok=False)
    return path


def _style(value):
    if not isinstance(value, dict) or set(value) - set(Style.__dataclass_fields__):
        raise ValueError("unknown style fields")
    result = deepcopy(value)
    if "safe" in result:
        safe = result["safe"]
        if not isinstance(safe, (list, tuple)) or len(safe) != 4:
            raise ValueError("style.safe requires [x0, y0, x1, y1]")
        result["safe"] = Rect(*safe)
    if result.get("font_path") is not None:
        result["font_path"] = str(local_path(result["font_path"]))
    try:
        Style(**result)
    except (TypeError, AttributeError) as exc:
        raise ValueError("invalid style: " + str(exc)) from exc
    return result


def adapt_events(document, *, anchors=None):
    """Return (normalized provenance document, overlay-only events).

    anchors maps caller-owned object names to projected Rects at the first shot
    sample. anchor={object: name, side: left|right|top|bottom} is exclusive with
    position/target. Arrow tips stop OUTSIDE ink; they never point into an obstacle.
    """
    normalized = validate_events(document)
    events = []
    for event in normalized["events"]:
        if set(event) - EVENT_FIELDS:
            raise ValueError("unknown production event fields: " + str(sorted(set(event) - EVENT_FIELDS)))
        mapped = {k: deepcopy(v) for k, v in event.items()
                  if k not in {"timing_source", "provenance", "anchor"}}
        if "style" in mapped:
            mapped["style"] = _style(mapped["style"])
        if "anchor" in event:
            anchor = event["anchor"]
            if set(anchor) != {"object", "side"} or "position" in event or "target" in event:
                raise ValueError("anchor requires only object and side, without position/target")
            name, side = anchor["object"], anchor["side"]
            if not isinstance(name, str) or not anchors or name not in anchors:
                raise ValueError("anchor object must resolve through caller object map")
            rect = anchors[name]
            if not isinstance(rect, Rect) or side not in ("left", "right", "top", "bottom"):
                raise ValueError("anchor requires projected Rect and side left/right/top/bottom")
            x, y = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
            # The overlay reserves .012 around arrows; .03 clears that envelope.
            point = {"left": (rect.x0 - .03, y), "right": (rect.x1 + .03, y),
                     "top": (x, rect.y1 + .03), "bottom": (x, rect.y0 - .03)}[side]
            if mapped.get("kind") == "arrow":
                mapped["target"] = point
                mapped["position"] = (point[0] - .12 if side == "left" else point[0],
                                      point[1] + .12 if side != "left" else point[1])
            elif mapped.get("kind") == "label":
                mapped["position"] = point
            else:
                raise ValueError("object anchors are supported only for label and arrow")
        events.append(mapped)
    plan_overlays(events)  # Validate even events later suppressed by captions=False.
    return normalized, events


def narration_document(manifest, original_text):
    """No TTS imports. Existing core validates status/audio.duration_seconds."""
    document = narration_events(manifest, original_text)
    for event in document["events"]:
        event["kind"] = "subtitle"
        event["style"] = {"safe": [.08, .22, .80, .32]}
    return document


def project_important(scene, camera, objects, frames):
    """Return (all-sample obstacles, first-sample object-name rectangles).

    Evaluated mesh AABB corners conservatively enclose projected ink. A near-plane
    or overlay-depth crossing blocks the entire image (fail closed). Offscreen
    objects contribute nothing; an offscreen first-sample anchor cannot resolve.
    Frame and subframe are restored even when projection fails.
    """
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    if bpy.context.scene != scene or not frames:
        raise ValueError("projection requires active scene and nonempty shot samples")
    if not objects or any(obj.type != "MESH" for obj in objects.values()):
        raise ValueError("important object map must contain meshes")
    original = scene.frame_current, scene.frame_subframe
    protected, anchors = [], {}
    try:
        for index, frame in enumerate(frames):
            scene.frame_set(frame)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated_camera = camera.evaluated_get(depsgraph)
            depth = max(camera.data.clip_start * 2, .1)
            for name, obj in objects.items():
                evaluated = obj.evaluated_get(depsgraph)
                if not evaluated.data.vertices:
                    raise ValueError("important mesh has no evaluated vertices")
                points = [world_to_camera_view(scene, evaluated_camera,
                          evaluated.matrix_world @ Vector(c)) for c in evaluated.bound_box]
                if not all(math.isfinite(v) for p in points for v in p):
                    raise ValueError("nonfinite important-object projection")
                if min(p.z for p in points) <= depth * 1.01:
                    rect = Rect(0, 0, 1, 1)
                elif min(p.z for p in points) >= camera.data.clip_end:
                    continue
                else:
                    # Expand for numerical error; projection of a convex box with
                    # positive depth is bounded by its projected corner extrema.
                    x0 = max(0, min(p.x for p in points) - .003)
                    y0 = max(0, min(p.y for p in points) - .003)
                    x1 = min(1, max(p.x for p in points) + .003)
                    y1 = min(1, max(p.y for p in points) + .003)
                    if x0 >= x1 or y0 >= y1:
                        continue
                    rect = Rect(x0, y0, x1, y1)
                protected.append(rect)
                if index == 0:
                    anchors[name] = rect
    finally:
        scene.frame_set(original[0], subframe=original[1])
    return tuple(protected), anchors


def _box(scene, name, center, scale, color):
    """New procedural mesh only; no operators, selection, assets, or deletions."""
    import bpy
    vertices = [(center[0] + x * scale[0], center[1] + y * scale[1], center[2] + z * scale[2])
                for x, y, z in ((-1,-1,-1), (-1,-1,1), (-1,1,-1), (-1,1,1),
                                (1,-1,-1), (1,-1,1), (1,1,-1), (1,1,1))]
    faces = [(2, 6, 4, 0), (5, 7, 3, 1), (4, 5, 1, 0),
             (3, 7, 6, 2), (1, 3, 2, 0), (6, 7, 5, 4)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    material = bpy.data.materials.new(name + "Material")
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    material.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (*color, 1)
    obj.data.materials.append(material)
    return obj


def build_demo(document, *, profile="shorts_preview", preset="full_body", captions=True):
    """Create a NEW scene, return (scene, rig, overlay_result, JSON-ready report).

    Caller scene/context is restored. Fixture keys translate a rigid pose only;
    this is not locomotion or a replacement for any character controller.
    """
    import bpy

    if profile not in PROFILES or preset not in PRESET_Z_FRACTIONS:
        raise ValueError("unknown profile or camera preset")
    previous = bpy.context.window.scene
    scene = bpy.data.scenes.new("ShortsProduction")
    bpy.context.window.scene = scene
    try:
        apply_profile(scene, profile)
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 4
        scene.render.threads_mode = "FIXED"
        scene.render.threads = 2
        scene.render.image_settings.file_format = "PNG"
        scene.frame_start, scene.frame_end = 1, 241
        world = bpy.data.worlds.new("ShortsWorld")
        world.use_nodes = True
        world.node_tree.nodes.get("Background").inputs[0].default_value = (.12, .15, .20, 1)
        world.node_tree.nodes.get("Background").inputs[1].default_value = .5
        scene.world = world
        blue = (.14, .35, .55)
        parts = [_box(scene, "FacelessTorso", (0, 0, 1.18), (.22, .12, .35), blue),
                 _box(scene, "FacelessHead", (0, 0, 1.78), (.16, .13, .20), (.65, .72, .8))]
        for side in (-1, 1):
            parts.append(_box(scene, "PoseArm", (side * .32, 0, 1.15), (.08, .10, .38), blue))
            parts.append(_box(scene, "PoseLeg", (side * .12, 0, .43), (.09, .11, .43), blue))
        for part in parts:
            for frame, x in zip(SHOT_FRAMES, (-.06, .06, -.06)):
                part.location.x = x
                part.keyframe_insert("location", frame=frame)
        relic = _box(scene, "ImportantRelic", (.67, 0, .90), (.10, .12, .14), (.8, .48, .08))
        _box(scene, "Ground", (0, 0, -.06), (10, 10, .05), (.06, .08, .10))
        light_data = bpy.data.lights.new("ShortsKey", "AREA")
        light_data.energy = 450
        light_data.shape = "DISK"
        light_data.size = 4
        light = bpy.data.objects.new("ShortsKey", light_data)
        scene.collection.objects.link(light)
        light.location = (0, -3, 5)
        from mathutils import Vector
        light.rotation_euler = Vector((0, 3, -4)).to_track_quat("-Z", "Y").to_euler()
        rig = create_tracking_camera(scene, parts, SHOT_FRAMES, preset=preset, safe_zone=SUBJECT_SAFE)
        scene.camera = rig.camera
        # Camera API chooses a large near plane suitable for geometry alone.
        # Explicitly reserve an overlay layer at depth .1, in front of all ink.
        rig.camera.data.clip_start = .01
        important = {"relic": relic, **{part.name: part for part in parts}}
        protected, anchors = project_important(scene, rig.camera, important, SHOT_FRAMES)
        normalized, events = adapt_events(document, anchors=anchors)
        result = create_overlays(scene, rig.camera, events, protected=protected, captions=captions,
                                 style=Style(animation="none"))
        end = max((e["end"] for e in normalized["events"]), default=0)
        scene.frame_end = max(61, math.ceil(end * scene.render.fps) + 1)
        scene.frame_set(1)
        report = {"profile": profile, "preset": preset, "sample_frames": list(SHOT_FRAMES),
                  "captions": captions, "normalized_events": normalized,
                  "plan": asdict(result.plan), "protected": [asdict(r) for r in protected],
                  "limitations": ["Protection only at requested samples, not continuous motion",
                                  "Object anchors fixed at first sample; arrows end outside ink",
                                  "Timing provenance is caller-attested; estimates are not verified",
                                  "Pose translation fixture only; no locomotion/controller"],
                  "render": {"engine": "CYCLES", "device": "CPU", "threads": 2, "samples": 4,
                             "resolution": [scene.render.resolution_x, scene.render.resolution_y],
                             "percentage": scene.render.resolution_percentage}}
        return scene, rig, result, report
    finally:
        bpy.context.window.scene = previous


def preview_settings(scene):
    """Percentage-only preview scaling; preserve the fitted/typographic aspect.

    All four supported profiles produce a longest axis of 480 pixels. Production
    dimensions, camera fit, pixel aspect and typography remain unchanged.
    """
    width, height = scene.render.resolution_x, scene.render.resolution_y
    percentage = min(100, 48000 // max(width, height))
    if percentage < 1:
        raise ValueError("profile too large for a bounded percentage-only preview")
    return {"percentage": percentage,
            "resolution": [width * percentage // 100, height * percentage // 100]}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="New-scene Shorts build; no animation or inference. Relative worktree paths only.")
    parser.add_argument("--output", required=True, help="NEW exclusive output directory")
    parser.add_argument("--events", default="examples/shorts/events.json", help="Editable version-1 events JSON")
    parser.add_argument("--profile", choices=tuple(PROFILES), default="shorts_preview", help="Saved output profile at 100%%; previews preserve its aspect with longest axis 480px")
    parser.add_argument("--preset", choices=tuple(PRESET_Z_FRACTIONS), default="full_body")
    parser.add_argument("--no-captions", action="store_true", help="Disable subtitle/caption/keyword events, retain other overlays")
    parser.add_argument("--manifest", help="Optional narration JSON; requires --original-text")
    parser.add_argument("--original-text", help="Separate UTF-8 original text; requires --manifest")
    parser.add_argument("--preview", nargs="+", type=int, default=[], metavar="FRAME", help="Opt-in 1–3 distinct positive still frames; temporary 25%%/50%% scaling, never animation")
    args = parser.parse_args(argv)
    if len(args.preview) > 3 or len(set(args.preview)) != len(args.preview) or any(f < 1 for f in args.preview):
        raise ValueError("preview requires 1–3 distinct positive frames")
    if bool(args.manifest) != bool(args.original_text):
        raise ValueError("--manifest and --original-text must be supplied together")
    for value in (args.output, args.events, args.manifest, args.original_text):
        if value:
            local_path(value)
    return args


def main(argv=None):
    args = parse_args(argv)
    source = json.loads(local_path(args.events).read_text(encoding="utf-8"))
    document = validate_events(source)
    if args.manifest:
        narration = narration_document(json.loads(local_path(args.manifest).read_text(encoding="utf-8")),
                                       local_path(args.original_text).read_text(encoding="utf-8"))
        document["events"].extend(narration["events"])
    # Validate style/path fields before Blender creation; anchors resolve later.
    for event in document["events"]:
        if "style" in event:
            _style(event["style"])
    # Reject an existing output before building, but reserve only after successful
    # semantic/anchor validation so rejected input leaves no stored output behind.
    if local_path(args.output).exists():
        raise FileExistsError("output directory already exists")
    import bpy
    scene, rig, result, report = build_demo(document, profile=args.profile, preset=args.preset,
                                           captions=not args.no_captions)
    output = reserve_output(args.output)
    preview = preview_settings(scene) if args.preview else None
    report["preview_frames"] = args.preview
    report["preview_resolution"] = preview["resolution"] if preview else None
    report["preview_percentage"] = preview["percentage"] if preview else None
    def write_json(name, data):
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    write_json("source-events.json", source)
    write_json("events.json", document)
    write_json("plan-report.json", report)
    # Library write stores only this scene and dependencies; unlike save_as_mainfile,
    # it does not change the caller's active file or include unrelated scene assets.
    bpy.data.libraries.write(str(output / "shorts.blend"), {scene})
    if args.preview:
        window = bpy.context.window
        previous_scene = window.scene
        original = (scene.render.resolution_percentage, scene.frame_current,
                    scene.frame_subframe, scene.render.filepath)
        try:
            # A named render scene alone is insufficient: evaluate animation in
            # the active scene so captions, arrows and camera keys follow time.
            window.scene = scene
            scene.render.resolution_percentage = preview["percentage"]
            for frame in args.preview:
                scene.frame_set(frame)
                bpy.context.view_layer.update()
                scene.render.filepath = str(output / ("preview-%04d.png" % frame))
                bpy.ops.render.render(write_still=True, scene=scene.name)
        finally:
            try:
                scene.render.resolution_percentage = original[0]
                scene.render.filepath = original[3]
                scene.frame_set(original[1], subframe=original[2])
                bpy.context.view_layer.update()
            finally:
                window.scene = previous_scene
    print(json.dumps({"output": str(output.relative_to(ROOT)), "placed": len(result.plan.placements),
                      "suppressed": [asdict(s) for s in result.plan.suppressed]}, ensure_ascii=False))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else None)
