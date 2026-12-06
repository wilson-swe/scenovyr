"""Independent perspective framing; Blender imports occur only in Blender APIs.

Axes: world Z up, camera looks along +Y with local X along world +X.
Rectangles use normalized image coordinates, with Y increasing from the bottom.
"""
from dataclasses import dataclass
from itertools import product
import math


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


@dataclass(frozen=True)
class SafeZone:
    x_min: float = .08
    x_max: float = .80
    y_min: float = .22
    y_max: float = .86

    def __post_init__(self):
        for low, high in ((self.x_min, self.x_max), (self.y_min, self.y_max)):
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                   for v in (low, high)) or not 0 <= low < high <= 1:
                raise ValueError("safe zone must satisfy 0 <= min < max <= 1 on each axis")


PRESET_Z_FRACTIONS = {"full_body": (0.0, 1.0), "medium": (.45, 1.0), "close_up": (.72, 1.0)}


def _bounds(bounds):
    try:
        low, high = tuple(tuple(p) for p in bounds)
        valid = len(low) == len(high) == 3 and all(
            not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
            for v in low + high)
        valid = valid and all(a <= b for a, b in zip(low, high)) and low != high
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError("bounds must contain finite ordered 3D min/max points with nonzero extent")
    return low, high


def preset_bounds(bounds, preset="full_body"):
    """Crop only Z of a world AABB using heuristic humanoid height fractions."""
    low, high = _bounds(bounds)
    if not isinstance(preset, str) or preset not in PRESET_Z_FRACTIONS:
        raise ValueError("preset must be full_body, medium or close_up")
    start, end = PRESET_Z_FRACTIONS[preset]
    height = high[2] - low[2]
    return ((low[0], low[1], low[2] + start * height),
            (high[0], high[1], low[2] + end * height))


@dataclass(frozen=True)
class CameraFit:
    location: tuple
    target: tuple
    subject_center: tuple
    distance: float
    tan_half_horizontal: float
    tan_half_vertical: float
    bounds: tuple


def fit_bounds(bounds, *, aspect=9/16, preset="full_body", safe_zone=None,
               lens_mm=50.0, sensor_width_mm=36.0, minimum_depth=.1):
    """Solve a fixed-heading perspective camera for every corner of cropped bounds.

    Aspect is effective image width / height (including pixel aspect). Horizontal
    sensor fit is explicit; vertical FOV is derived from aspect, not a square or
    landscape approximation. Off-center safe rectangles translate the viewing ray.
    minimum_depth is a positive world-space clearance in front of the camera.
    """
    aspect = _positive(aspect, "aspect")
    lens_mm = _positive(lens_mm, "lens_mm")
    sensor_width_mm = _positive(sensor_width_mm, "sensor_width_mm")
    minimum_depth = _positive(minimum_depth, "minimum_depth")
    safe = SafeZone() if safe_zone is None else safe_zone
    if not isinstance(safe, SafeZone):
        raise ValueError("safe_zone must be a SafeZone")
    cropped = preset_bounds(bounds, preset)
    low, high = cropped
    center = tuple(a / 2 + b / 2 for a, b in zip(low, high))
    th = sensor_width_mm / (2 * lens_mm)
    tv = th / aspect
    horizontal_span = th * (safe.x_max - safe.x_min)
    vertical_span = tv * (safe.y_max - safe.y_min)
    if not all(math.isfinite(v) and v > 0 for v in (th, tv, horizontal_span, vertical_span)):
        raise ValueError("camera field of view exceeds finite numeric range")
    sx = (safe.x_min + safe.x_max - 1) * th
    sz = (safe.y_min + safe.y_max - 1) * tv
    distance = minimum_depth + (high[1] - low[1]) / 2
    for point in product(*zip(low, high)):
        dx, dy, dz = (v - c for v, c in zip(point, center))
        distance = max(distance,
                       abs(dx - sx * dy) / horizontal_span - dy,
                       abs(dz - sz * dy) / vertical_span - dy)
    # Tiny numerical slack prevents a boundary corner falling outside due to rounding.
    distance *= 1 + 1e-9
    location = (center[0] - sx * distance, center[1] - distance, center[2] - sz * distance)
    target = (location[0], center[1], location[2])
    if not all(math.isfinite(v) for v in location + target + (th, tv, distance)):
        raise ValueError("camera fit exceeds finite numeric range")
    return CameraFit(location, target, center, distance, th, tv, cropped)


def _frames(frames):
    try:
        frames = tuple(frames)
    except TypeError as exc:
        raise ValueError("frames must be a nonempty sequence of integer frames") from exc
    if not frames or any(isinstance(f, bool) or not isinstance(f, int) for f in frames):
        raise ValueError("frames must be a nonempty sequence of integer frames")
    if any(a >= b for a, b in zip(frames, frames[1:])):
        raise ValueError("frames must be strictly increasing and unique")
    return frames


def evaluated_world_bounds(subjects, depsgraph):
    """Return combined evaluated mesh world AABB; never change subject data."""
    from mathutils import Vector

    subjects = tuple(subjects)
    if not subjects or any(obj.type != "MESH" for obj in subjects):
        raise ValueError("subjects must be a nonempty mesh object sequence")
    points = []
    for obj in subjects:
        evaluated = obj.evaluated_get(depsgraph)
        if not evaluated.data.vertices:
            raise ValueError("subject meshes must have evaluated vertices")
        points.extend(tuple(evaluated.matrix_world @ Vector(corner)) for corner in evaluated.bound_box)
    return _bounds((tuple(min(p[i] for p in points) for i in range(3)),
                    tuple(max(p[i] for p in points) for i in range(3))))


def sample_subject_fits(scene, subjects, frames, *, preset="full_body", safe_zone=None,
                        lens_mm=50.0, sensor_width_mm=36.0, minimum_depth=.1):
    """Sample evaluated poses, restoring frame/subframe even on failure.

    Returns tuple of (frame, CameraFit). Does not create or key any objects.
    """
    import bpy

    frames = _frames(frames)
    subjects = tuple(subjects)
    if bpy.context.scene != scene:
        raise ValueError("scene must be the active Blender context scene")
    render = scene.render
    width = _positive(render.resolution_x, "resolution_x") * _positive(render.pixel_aspect_x, "pixel_aspect_x")
    height = _positive(render.resolution_y, "resolution_y") * _positive(render.pixel_aspect_y, "pixel_aspect_y")
    original_frame, original_subframe = scene.frame_current, scene.frame_subframe
    samples = []
    try:
        for frame in frames:
            scene.frame_set(frame)
            bounds = evaluated_world_bounds(subjects, bpy.context.evaluated_depsgraph_get())
            samples.append((frame, fit_bounds(bounds, aspect=width/height, preset=preset,
                                             safe_zone=safe_zone, lens_mm=lens_mm,
                                             sensor_width_mm=sensor_width_mm,
                                             minimum_depth=minimum_depth)))
    finally:
        scene.frame_set(original_frame, subframe=original_subframe)
    return tuple(samples)


@dataclass(frozen=True)
class CameraRig:
    camera: object
    target: object
    samples: tuple


def create_tracking_camera(scene, subjects, frames, *, name="ShortsCamera", preset="full_body",
                           safe_zone=None, lens_mm=50.0, sensor_width_mm=36.0,
                           minimum_depth=.1):
    """Create ONLY a new camera and target, with sampled smooth tracking keys.

    Existing scene objects and active camera are untouched. Assign scene.camera
    explicitly after inspecting the returned rig. Repeated calls create new rigs.
    """
    import bpy
    from mathutils import Vector

    samples = sample_subject_fits(scene, subjects, frames, preset=preset, safe_zone=safe_zone,
                                  lens_mm=lens_mm, sensor_width_mm=sensor_width_mm,
                                  minimum_depth=minimum_depth)
    data = bpy.data.cameras.new(name)
    data.type = "PERSP"
    data.lens = lens_mm
    data.sensor_width = sensor_width_mm
    data.sensor_fit = "HORIZONTAL"
    data.shift_x = data.shift_y = 0
    # Accommodate the closest/farthest sampled bounding corners without clipping.
    nearest = min(fit.bounds[0][1] - fit.location[1] for _, fit in samples)
    farthest = max(fit.bounds[1][1] - fit.location[1] for _, fit in samples)
    data.clip_start = max(.000001, nearest * .5)
    data.clip_end = max(data.clip_start * 2, farthest * 2)
    camera = bpy.data.objects.new(name, data)
    target = bpy.data.objects.new(name + "Target", None)
    scene.collection.objects.link(camera)
    scene.collection.objects.link(target)
    target.empty_display_type = "PLAIN_AXES"
    # Heading is constant: translation follows the subject without orbiting it.
    camera.rotation_euler = Vector((0, 1, 0)).to_track_quat("-Z", "Y").to_euler()
    for frame, fit in samples:
        camera.location = fit.location
        target.location = fit.target
        camera.keyframe_insert(data_path="location", frame=frame)
        target.keyframe_insert(data_path="location", frame=frame)
    constraint = camera.constraints.new("TRACK_TO")
    constraint.target = target
    constraint.track_axis = "TRACK_NEGATIVE_Z"
    constraint.up_axis = "UP_Y"
    # Set handle style explicitly across legacy and layered/slotted Action APIs.
    for obj in (camera, target):
        action = obj.animation_data.action
        if hasattr(action, "fcurves"):
            curves = action.fcurves
        else:
            slot = obj.animation_data.action_slot
            curves = [curve for layer in action.layers for strip in layer.strips
                      for curve in strip.channelbag(slot).fcurves]
        for curve in curves:
            for key in curve.keyframe_points:
                key.interpolation = "BEZIER"
                key.handle_left_type = key.handle_right_type = "AUTO_CLAMPED"
    # Evaluate at the caller's original time, not at the final inserted location.
    scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
    return CameraRig(camera, target, samples)
