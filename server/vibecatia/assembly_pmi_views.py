"""Write the AP242 camera and graphical PMI attached to saved assembly views."""

from functools import lru_cache

import build123d as bd


_EYE = {
    "iso": (1.25, -1.32, 0.85), "top": (0, 0, 1), "front": (0, -1, 0), "right": (1, 0, 0),
}
_CURVE_SET_NAMES = {
    "datum": "datum", "position": "position tolerance", "flatness": "flatness tolerance",
    "parallelism": "parallelism tolerance", "perpendicularity": "perpendicularity tolerance",
}


def _text(value):
    if all(32 <= ord(character) <= 126 for character in value):
        return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"
    return "'\\X2\\" + value.encode("utf-16-be").hex().upper() + "\\X0\\'"


def _real(value):
    base, separator, exponent = f"{value:.12G}".partition("E")
    return base + ("." if "." not in base else "") + separator + exponent


@lru_cache(maxsize=256)
def _outlines(text):
    letters = bd.Text(text, font_size=1, align=(bd.Align.MIN, bd.Align.MIN))
    curves = []
    for edge in letters.edges():
        count = 2 if edge.geom_type == bd.GeomType.LINE else 9
        curves.append(tuple(tuple(edge.position_at(index / (count - 1)))[:2] for index in range(count)))
    return letters.bounding_box().size.X, curves


def _rows(mark):
    if mark["kind"] == "datum":
        return [f"DATUM {mark['letter']}"]
    rows = []
    for row in [mark, *mark.get("refinements", [])]:
        datums = [datum["letter"] + (f" ({datum['boundary']})" if datum.get("boundary") else "")
                  for datum in row.get("datums", [])]
        tolerance = f"{row['value_mm']:.10g} mm" + (f" ({row['material']})" if row.get("material") else "")
        kind = "POSITION DIA" if mark["kind"] == "position" else mark["kind"].upper()
        rows.append(" | ".join([kind + " " + tolerance, *datums]))
    return rows


def _right(eye):
    return bd.Vector(0, 0, 1).cross(eye).normalized() if abs(eye.Z) < 0.99999 else bd.Vector(1, 0, 0)


def write_views(add, views, marks, semantics, bounds, representation, context):
    def point(coordinates):
        return add(f"CARTESIAN_POINT('',({','.join(map(_real, coordinates))}))")

    def direction(vector):
        return add(f"DIRECTION('',({','.join(map(_real, vector))}))")

    def axes(location, normal, right):
        return add(f"AXIS2_PLACEMENT_3D('',{point(location)},{direction(normal)},{direction(right)})")

    def polyline(coordinates):
        return add(f"POLYLINE('',({','.join(map(point, coordinates))}))")

    null_style = add("PRESENTATION_STYLE_ASSIGNMENT((NULL_STYLE(.NULL.)))")
    projection = point((0, 0, 0))
    origin = add(f"AXIS2_PLACEMENT_3D('',{projection},$,$)")
    mapping = add(f"REPRESENTATION_MAP({origin},{representation})")
    mapped = add(f"MAPPED_ITEM('',{mapping},{origin})")
    geometry = add(f"STYLED_ITEM('',({null_style}),{mapped})")
    ink = add("COLOUR_RGB('PMI',0.15,0.2,0.25)")
    font = add("DRAUGHTING_PRE_DEFINED_CURVE_FONT('continuous')")
    curve_style = add(f"CURVE_STYLE('',{font},POSITIVE_LENGTH_MEASURE(0.1),{ink})")
    display = add(f"PRESENTATION_STYLE_ASSIGNMENT(({curve_style}))")
    span = max(bounds.size.length, 1.0)
    font_size = span / 56
    planes, callouts = {}, {}
    for index, mark in enumerate(marks):
        entry = mark.details
        identifier = entry["id"]
        # Choose a common readable plane when an annotation belongs to several orthographic views.
        used = {view.orientation for view in views if identifier in view.marks} or {"iso"}
        eye = sum((bd.Vector(*_EYE[name]).normalized() for name in sorted(used)), bd.Vector()).normalized()
        right = _right(eye)
        up = eye.cross(right).normalized()
        anchor = bd.Vector(*mark.world_point)
        offset = anchor + right * (font_size * 3) + up * (font_size * (1.8 + 1.7 * (index % 4)))
        rows = [_outlines(line) for line in _rows(entry)]
        width = max(row[0] for row in rows) + 1.4
        curves = []

        def at(x, y):
            return offset + (right * x + up * y) * font_size

        for row, (_, outlines) in enumerate(rows):
            base = -1.45 * row
            for contour in outlines:
                curves.append(polyline(at(x + 0.7, y + base + 0.3) for x, y in contour))
            curves.append(polyline(at(x, y + base) for x, y in [(0, 0), (width, 0), (width, 1.45), (0, 1.45), (0, 0)]))
        for target in (mark, *mark.other_targets):
            touch = bd.Vector(*target.world_point)
            projected = touch + eye * ((anchor - touch).dot(eye))
            curves.append(polyline([projected, at(0, 0.72)]))
        contents = add(f"GEOMETRIC_CURVE_SET('{_CURVE_SET_NAMES[entry['kind']]}',({','.join(curves)}))")
        occurrence = add(f"ANNOTATION_CURVE_OCCURRENCE('{identifier}',({display}),{contents})")
        callout = add(f"DRAUGHTING_CALLOUT('{identifier}',({occurrence}))")
        plane = add(f"PLANE('',{axes(offset, eye, right)})")
        planes[identifier] = add(f"ANNOTATION_PLANE('',({null_style}),{plane},({callout}))")
        callouts[identifier] = callout

    global_contents = ",".join([geometry, *planes.values()])
    global_view = add(f"DRAUGHTING_MODEL('',({global_contents}),{context})")
    for identifier, references in semantics.items():
        for reference in references:
            add(f"DRAUGHTING_MODEL_ITEM_ASSOCIATION('PMI representation to presentation link','',"
                f"{reference},{global_view},{callouts[identifier]})")

    for view in views:
        name = _text(view.name)
        eye = bd.Vector(*_EYE[view.orientation]).normalized()
        distance = 2.3 * span
        reference_system = axes(bounds.center() + eye * distance, -eye, _right(eye))
        # Include the whole model and its surrounding callouts without applying front/back clipping.
        width, height = 2.1 * span, 1.5 * span
        window_origin = add(f"AXIS2_PLACEMENT_2D('',{point((-width / 2, -height / 2))},$)")
        window = add(f"PLANAR_BOX('',{_real(width)},{_real(height)},{window_origin})")
        volume = add(f"VIEW_VOLUME(.CENTRAL.,{projection},{_real(distance)},0.,.F.,0.,.F.,.T.,{window})")
        camera = add(f"CAMERA_MODEL_D3({name},{reference_system},{volume})")
        visible = ",".join([geometry, camera, *(callouts[identifier] for identifier in view.marks)])
        saved = add(f"DRAUGHTING_MODEL({name},({visible}),{context})")
        add(f"MECHANICAL_DESIGN_AND_DRAUGHTING_RELATIONSHIP('','',{saved},{global_view})")
