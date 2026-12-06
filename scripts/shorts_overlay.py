"""Standalone camera typography. Pure planning imports no Blender or sibling modules."""
from dataclasses import dataclass, replace
import math
from typing import Callable, Mapping, Optional, Tuple

KINDS = frozenset(("subtitle", "title", "keyword", "date", "location", "label", "caption", "arrow"))
CAPTIONS = frozenset(("subtitle", "caption", "keyword"))


def _finite(*values):
    return all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)


@dataclass(frozen=True)
class Rect:
    """Normalized bottom-origin rectangle, including its edges."""
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self):
        if not _finite(self.x0, self.y0, self.x1, self.y1) or self.x0 >= self.x1 or self.y0 >= self.y1:
            raise ValueError("rectangle must have finite positive area")

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.y1 - self.y0

    def contains(self, other):
        return self.x0 <= other.x0 and self.y0 <= other.y0 and self.x1 >= other.x1 and self.y1 >= other.y1

    def overlaps(self, other):
        return self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1


@dataclass(frozen=True)
class Style:
    safe: Rect = Rect(.08, .22, .80, .86)
    size: float = .04
    min_size: float = .018
    padding: float = .012
    color: tuple = (1., 1., 1., 1.)
    backing: tuple = (.015, .015, .02, 1.)
    highlight: tuple = (1., .72, .04, 1.)
    animation: str = "fade"
    animation_seconds: float = .15
    font_path: Optional[str] = None

    def __post_init__(self):
        if not Rect(0, 0, 1, 1).contains(self.safe):
            raise ValueError("safe region must be inside normalized frame")
        if not _finite(self.size, self.min_size, self.padding, self.animation_seconds) or not 0 < self.min_size <= self.size or self.padding < 0 or self.animation_seconds < 0:
            raise ValueError("invalid style dimensions or duration")
        if self.animation not in ("none", "fade", "slide", "pop"):
            raise ValueError("animation must be none, fade, slide or pop")
        for color in (self.color, self.backing, self.highlight):
            if len(color) != 4 or not _finite(*color) or not all(0 <= c <= 1 for c in color):
                raise ValueError("colors must be RGBA in [0, 1]")


@dataclass(frozen=True)
class Placement:
    index: int
    kind: str
    text: str
    start: float
    end: float
    rect: Rect
    size: float
    style: Style
    target: Optional[Tuple[float, float]] = None
    # Arrow envelope is reserved in addition to the text backing.
    arrow_rect: Optional[Rect] = None


@dataclass(frozen=True)
class Suppressed:
    index: int
    reason: str


@dataclass(frozen=True)
class Plan:
    placements: tuple
    suppressed: tuple


def frame_window(start, end, fps):
    """Return [first_visible, first_hidden); frame 1 represents time zero."""
    if not _finite(start, end, fps) or start < 0 or end <= start or fps <= 0:
        raise ValueError("require 0 <= start < end and positive finite fps")
    return math.ceil(start * fps) + 1, math.ceil(end * fps) + 1


def estimate_measure(text, size):
    """Conservative estimate only; Blender creation replans using actual font bounds."""
    lines = text.split("\n")
    return max(len(line) for line in lines) * size * .7, len(lines) * size * 1.35


def _fit(text, style, measure):
    max_width = style.safe.width - 2 * style.padding
    max_height = style.safe.height - 2 * style.padding
    size = style.size
    while True:
        lines = []
        for paragraph in text.split("\n"):
            line = ""
            for word in paragraph.split(" "):
                candidate = line + " " + word if line else word
                if measure(candidate, size)[0] <= max_width:
                    line = candidate
                else:
                    if line:
                        lines.append(line)
                    line = word
            lines.append(line)
        wrapped = "\n".join(lines)
        width, height = measure(wrapped, size)
        if not _finite(width, height) or width < 0 or height <= 0:
            raise ValueError("measure must return finite nonnegative width and positive height")
        if width <= max_width and height <= max_height:
            return wrapped, size, width + 2 * style.padding, height + 2 * style.padding
        if size <= style.min_size:
            return None
        size = max(style.min_size, size * .9)


def plan_overlays(events, *, style=None, protected=(), captions=True, measure: Callable = estimate_measure):
    """Validate and greedily place editable event dicts, reserving concurrent bounds.

    Event order is priority. Protected Rects apply for the whole plan. Position is
    a preferred center, not permission to violate safety. No semantic occlusion.
    """
    style = style or Style()
    protected = tuple(protected)
    for rect in protected:
        if not isinstance(rect, Rect) or not Rect(0, 0, 1, 1).contains(rect):
            raise ValueError("protected rectangles must be normalized Rects")
    placements, suppressed = [], []
    allowed = {"kind", "text", "start", "end", "style", "position", "target"}
    for index, event in enumerate(events):
        if not isinstance(event, Mapping) or set(event) - allowed:
            raise ValueError("event has unknown fields or is not a mapping")
        kind, text = event.get("kind"), event.get("text")
        if kind not in KINDS or not isinstance(text, str) or not text.strip():
            raise ValueError("event requires supported kind and nonempty Unicode text")
        start, end = event.get("start"), event.get("end")
        frame_window(start, end, 1)
        current = replace(style, **event.get("style", {}))
        position = event.get("position", ((current.safe.x0 + current.safe.x1) / 2, current.safe.y0 + .10))
        target = event.get("target")
        for point in (position, target) if target is not None else (position,):
            if len(point) != 2 or not _finite(*point) or not all(0 <= v <= 1 for v in point):
                raise ValueError("position/target must be normalized (x, y)")
        if kind == "arrow" and target is None:
            raise ValueError("arrow requires target")
        if not captions and kind in CAPTIONS:
            suppressed.append(Suppressed(index, "captions disabled"))
            continue
        fitted = _fit(text, current, measure)
        if fitted is None:
            suppressed.append(Suppressed(index, "text does not fit"))
            continue
        wrapped, size, width, height = fitted
        obstacles = list(protected)
        for p in placements:
            if start < p.end and p.start < end:
                obstacles.append(p.rect)
                if p.arrow_rect:
                    obstacles.append(p.arrow_rect)
        # Preferred point first, then edge/obstacle-derived candidates (no grid gaps).
        xs = [position[0], current.safe.x0 + width / 2, current.safe.x1 - width / 2]
        ys = [position[1], current.safe.y0 + height / 2, current.safe.y1 - height / 2]
        for r in obstacles:
            xs.extend((r.x0 - width / 2 - .001, r.x1 + width / 2 + .001))
            ys.extend((r.y0 - height / 2 - .001, r.y1 + height / 2 + .001))
        found = None
        for y in ys:
            for x in xs:
                rect = Rect(x - width / 2, y - height / 2, x + width / 2, y + height / 2)
                arrow = None
                if kind == "arrow":
                    margin = .012
                    arrow = Rect(min(x, target[0]) - margin, min(y, target[1]) - margin,
                                 max(x, target[0]) + margin, max(y, target[1]) + margin)
                bounds = [rect] + ([arrow] if arrow else [])
                if all(current.safe.contains(b) and not any(b.overlaps(r) for r in obstacles) for b in bounds):
                    found = Placement(index, kind, wrapped, start, end, rect, size, current, target, arrow)
                    break
            if found:
                break
        if found:
            placements.append(found)
        else:
            suppressed.append(Suppressed(index, "no safe placement"))
    return Plan(tuple(placements), tuple(suppressed))


@dataclass(frozen=True)
class OverlayResult:
    plan: Plan
    objects: tuple


def create_overlays(scene, camera, events, *, style=None, protected=(), captions=True,
                    disable_dof=True, name="ShortsOverlay"):
    """Create camera-parented emission text/backing and procedural arrow meshes.

    Perspective/orthographic cameras only. Actual Blender font bounds drive a
    second layout; pure estimates are never used for final placement. Explicit
    disable_dof=True disables camera DOF globally (see documentation).
    """
    import bpy
    from mathutils import Vector

    style = style or Style()
    events = list(events)
    protected = tuple(protected)
    # Validate all events before creating any scene objects or changing camera.
    plan_overlays(events, style=style, protected=protected, captions=captions)
    if camera.type != "CAMERA" or camera.data.type not in ("PERSP", "ORTHO"):
        raise ValueError("a perspective or orthographic camera is required")
    if camera.data.dof.use_dof and not disable_dof:
        raise ValueError("overlay camera DOF must be disabled; use an isolated overlay scene")
    if any(abs(s - 1) > 1e-6 for s in camera.matrix_world.to_scale()):
        raise ValueError("camera world scale must be unit scale")
    depth = max(camera.data.clip_start * 2, .1)
    if depth >= camera.data.clip_end:
        raise ValueError("camera clip range too small for overlay")
    corners = camera.data.view_frame(scene=scene)
    coords = [v * (depth / abs(v.z)) if camera.data.type == "PERSP" else Vector((v.x, v.y, -depth)) for v in corners]
    left, right = min(v.x for v in coords), max(v.x for v in coords)
    bottom, top = min(v.y for v in coords), max(v.y for v in coords)
    width, height = right - left, top - bottom

    fonts = {}
    def font_for(s):
        if s.font_path and s.font_path not in fonts:
            fonts[s.font_path] = bpy.data.fonts.load(s.font_path, check_existing=True)
        return fonts.get(s.font_path)

    # Each event may select a different local font. Temporary measurement objects
    # are removed in finally, even if font loading or layout fails.
    curve = bpy.data.curves.new(name + "Measure", "FONT")
    probe = bpy.data.objects.new(name + "Measure", curve)
    scene.collection.objects.link(probe)
    try:
        def actual_measure(text, size, s):
            curve.body = text
            curve.size = size * height
            curve.align_x = "LEFT"
            curve.align_y = "BOTTOM_BASELINE"
            curve.font = font_for(s) or bpy.data.fonts.get("Bfont") or curve.font
            scene.view_layers[0].update()
            return probe.dimensions.x / width, probe.dimensions.y / height

        # The pure planner's measurement callback has no event context.
        # Require one font per call so measurement and final glyphs always agree.
        paths = {replace(style, **e.get("style", {})).font_path for e in events}
        if len(paths) > 1:
            raise ValueError("use one font_path per create_overlays call")
        measure_style = replace(style, font_path=next(iter(paths), style.font_path))
        plan = plan_overlays(events, style=style, protected=protected, captions=captions,
                             measure=lambda t, s: actual_measure(t, s, measure_style))
    finally:
        bpy.data.objects.remove(probe, do_unlink=True)
        bpy.data.curves.remove(curve)
    if disable_dof:
        camera.data.dof.use_dof = False
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    objects = []
    fps = scene.render.fps / scene.render.fps_base

    def material(label, color):
        mat = bpy.data.materials.new(label)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.clear()
        output = nodes.new("ShaderNodeOutputMaterial")
        emission = nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = color
        transparent = nodes.new("ShaderNodeBsdfTransparent")
        mix = nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = color[3]
        links = mat.node_tree.links
        links.new(transparent.outputs[0], mix.inputs[1])
        links.new(emission.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], output.inputs["Surface"])
        # Blender 4.2+ and earlier Eevee transparency APIs.
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"
        elif hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
        return mat, mix.inputs[0]

    def mesh_object(label, vertices, faces):
        mesh = bpy.data.meshes.new(label)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        return bpy.data.objects.new(label, mesh)

    def local(x, y, z=0):
        return (left + x * width, bottom + y * height, -depth + z)

    def finish(obj, p, color):
        collection.objects.link(obj)
        obj.parent = camera
        obj["overlay_event_index"] = p.index
        mat, alpha = material(obj.name + "Material", color)
        obj.data.materials.append(mat)
        first, hidden = frame_window(p.start, p.end, fps)
        for frame, value in ((0, True), (first, False), (hidden, True)):
            obj.hide_render = value
            obj.hide_viewport = value
            obj.keyframe_insert("hide_render", frame=frame)
            obj.keyframe_insert("hide_viewport", frame=frame)
        if obj.animation_data:
            # Visibility booleans use constant interpolation, never rounded fades.
            action = obj.animation_data.action
            if hasattr(action, "fcurves"):
                for fc in action.fcurves:
                    for key in fc.keyframe_points:
                        key.interpolation = "CONSTANT"
        ramp = min(max(0, round(p.style.animation_seconds * fps)), max(0, (hidden - first - 1) // 2))
        if ramp and p.style.animation == "fade":
            for f, value in ((first, 0), (first + ramp, color[3]), (hidden - 1 - ramp, color[3]), (hidden - 1, 0)):
                alpha.default_value = value
                alpha.keyframe_insert("default_value", frame=f)
        elif ramp and p.style.animation == "pop":
            # Shrink about real geometry center, including unusual font bearings.
            scene.view_layers[0].update()
            center = sum((Vector(v) for v in obj.bound_box), Vector()) / 8
            base = obj.location.copy()
            for f, scale in ((first, .8), (first + ramp, 1)):
                obj.scale = (scale,) * 3
                obj.location = base + center * (1 - scale)
                obj.keyframe_insert("scale", frame=f)
                obj.keyframe_insert("location", frame=f)
        elif ramp and p.style.animation == "slide" and obj.type == "FONT":
            # Text slides within the backing's padding; backing/arrow stay fixed.
            base = obj.location.copy()
            for f, offset in ((first, -p.style.padding * height * .5), (first + ramp, 0)):
                obj.location = base + Vector((0, offset, 0))
                obj.keyframe_insert("location", frame=f)
        objects.append(obj)

    for p in plan.placements:
        r, s = p.rect, p.style
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        backing = mesh_object(name + "Backing", [local(r.x0, r.y0), local(r.x1, r.y0), local(r.x1, r.y1), local(r.x0, r.y1)], [(0, 1, 2, 3)])
        # Origin at the rectangle center keeps pop animation inside its bounds.
        origin = Vector(local(cx, cy))
        for vertex in backing.data.vertices:
            vertex.co -= origin
        backing.location = origin
        finish(backing, p, s.backing)
        text_curve = bpy.data.curves.new(name + "Text", "FONT")
        text_curve.body = p.text
        text_curve.size = p.size * height
        text_curve.align_x = "LEFT"
        text_curve.align_y = "BOTTOM_BASELINE"
        if font_for(s):
            text_curve.font = font_for(s)
        text = bpy.data.objects.new(name + "Text", text_curve)
        collection.objects.link(text)
        scene.view_layers[0].update()
        bounds = [Vector(v) for v in text.bound_box]
        min_x, max_x = min(v.x for v in bounds), max(v.x for v in bounds)
        min_y, max_y = min(v.y for v in bounds), max(v.y for v in bounds)
        # Center real ink bounds; compensate z perspective so text does not grow
        # beyond measured bounds when placed just in front of the backing.
        front = depth * .001
        factor = (depth - front) / depth if camera.data.type == "PERSP" else 1
        text_curve.size *= factor
        text.location = (origin.x * factor - (min_x + max_x) / 2 * factor,
                         origin.y * factor - (min_y + max_y) / 2 * factor, -depth + front)
        collection.objects.unlink(text)
        finish(text, p, s.highlight if p.kind == "keyword" else s.color)
        if p.kind == "arrow":
            # Procedural shaft quad + triangular head, all inside reserved envelope.
            a, b = Vector(local(cx, cy, front)), Vector(local(*p.target, z=front))
            delta = b - a
            if delta.length > 1e-9:
                direction = delta.normalized()
                normal = Vector((-direction.y, direction.x, 0))
                thickness = min(width, height) * .004
                head_length = min(delta.length * .4, min(width, height) * .02)
                neck = b - direction * head_length
                verts = [a + normal * thickness, a - normal * thickness,
                         neck - normal * thickness, neck + normal * thickness,
                         neck + normal * thickness * 2, neck - normal * thickness * 2, b]
                arrow = mesh_object(name + "Arrow", [v - origin for v in verts], [(0, 1, 2, 3), (4, 5, 6)])
                arrow.location = origin
                finish(arrow, p, s.highlight)
    scene.frame_set(scene.frame_current)
    return OverlayResult(plan, tuple(objects))
