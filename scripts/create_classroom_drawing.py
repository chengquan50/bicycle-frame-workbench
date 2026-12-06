"""Generate the original classroom frame drawing using millimetres throughout."""
from math import dist
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop" / "ezdxf-1.4.4.zip"))
import ezdxf


def draw(destination):
    document = ezdxf.new("R2010")
    document.units = ezdxf.units.MM
    sheet = document.modelspace()
    for name, color in (("EDGES", 7), ("CENTER", 4), ("NOTES", 7), ("DIM", 3)):
        document.layers.new(name, dxfattribs={"color": color})

    def line(a, b, layer):
        sheet.add_line(a, b, dxfattribs={"layer": layer})

    def label(point, content, size=7):
        sheet.add_text(content, dxfattribs={"insert": point, "height": size, "layer": "NOTES"})

    def sleeve(start, end, diameter):
        length = dist(start, end)
        nx = (start[1] - end[1]) * diameter / (2 * length)
        ny = (end[0] - start[0]) * diameter / (2 * length)
        corners = [(start[0]+nx, start[1]+ny), (end[0]+nx, end[1]+ny),
                   (end[0]-nx, end[1]-ny), (start[0]-nx, start[1]-ny)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            line(a, b, "EDGES")
        line(start, end, "CENTER")

    def ring(center, diameter):
        sheet.add_circle(center, diameter / 2, dxfattribs={"layer":"EDGES"})

    def dimension(start, end, offset, text="<>"):
        dim = sheet.add_aligned_dim(start, end, distance=offset, text=text,
                                    dxfattribs={"layer": "DIM"}, override={"dimtxt": 6, "dimasz": 3})
        dim.dimension.dxf.actual_measurement = dist(start, end)
        dim.render()

    rear, bb = (-410, 38), (0, 0)
    seat, head_bottom, head_top = (-113, 418), (398, 358), (367, 453)
    for a, b, od in ((bb, seat, 32), (head_bottom, head_top, 40),
                     (seat, head_top, 29), (bb, head_bottom, 37),
                     (rear, bb, 22), (rear, seat, 16)):
        sleeve(a, b, od)
    ring(bb, 49)
    ring(bb, 41)
    dropout = document.blocks.new("TeachingDropout")
    boundary = [(0, 6), (-17, 6), (-17, 18), (19, 23), (34, -5),
                (18, -15), (-17, -15), (-17, -6), (0, -6)]
    for a, b in zip(boundary, boundary[1:]):
        dropout.add_line(a, b, dxfattribs={"layer": "EDGES"})
    dropout.add_arc((0, 0), 6, -90, 90, dxfattribs={"layer": "EDGES"})
    dropout.add_circle((0, 0), 6, dxfattribs={"layer": "EDGES"})
    sheet.add_blockref("TeachingDropout", rear)
    dimension(rear, bb, -65, "RC = <>")
    dimension(head_bottom, head_top, -55, "%%c40 x %%c34 x <>")
    dimension(bb, seat, 56, "SEAT L = <>")
    label((-67, 187), "SEAT %%c32x1.6T", 5)
    label((97, 450), "TOP %%c29x1.5T", 5)
    label((191, 189), "DOWN %%c37x1.8T", 5)
    label((-290, 35), "CHAINSTAY %%c22x1.5T", 5)
    label((-301, 201), "SEATSTAY %%c16x1.2T", 5)

    # Independent plan view of the shell, with both end faces dimensioned.
    for a, b in [((505, 185), (554, 185)), ((554, 185), (554, 255)),
                 ((554, 255), (505, 255)), ((505, 255), (505, 185))]:
        line(a, b, "EDGES")
    dimension((505, 185), (554, 185), -20, "%%c<>")
    dimension((554, 185), (554, 255), -21)
    label((474, 281), "BOTTOM BRACKET / PLAN", 7)

    # The two inner faces in rear view witness the transverse clear spacing.
    for inner, outer in ((500, 495), (628, 633)):
        for a, b in [((inner, 25), (outer, 25)), ((outer, 25), (outer, 65)),
                     ((outer, 65), (inner, 65)), ((inner, 65), (inner, 25))]:
            line(a, b, "EDGES")
    dimension((500, 25), (628, 25), -22)
    label((474, 92), "DROPOUT PAIR / END VIEW", 7)
    label((-460, 559), "CLASSROOM FRAME / SIDE VIEW", 14)
    label((-460, 533), "Unit: mm   |   Original teaching drawing", 8)
    label((-415, -105), "Rear axle datum")
    label((-102, -105), "Bottom bracket: OD 49 / ID 41 / width 70")
    label((-450, -130), "Round tube OD x wall: top 29 x 1.5; down 37 x 1.8; seat 32 x 1.6")
    label((-450, -153), "Head: OD 40 / ID 34; chainstay OD 22; seatstay OD 16")
    label((-450, -178), "Rear opening 128; plates 5 thick. Straight stays symmetrical about frame centre.")
    document.set_modelspace_vport(height=930, center=(65, 165))
    destination.parent.mkdir(parents=True, exist_ok=True)
    document.saveas(destination)


if __name__ == "__main__":
    draw(ROOT / "examples" / "classroom-frame.dxf")
