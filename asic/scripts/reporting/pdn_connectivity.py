"""Electrical connectivity of the power grid, measured from the geometry.

OpenROAD's power-grid checker starts from one node and reports everything not
reachable from it; with the fragmented OpenRAM power pins it reports millions of
false violations here. This check instead joins every overlapping wire and via of
a supply net and verifies that all standard-cell rails are on the largest group.
It does not replace LVS, which also checks the macro and pad pins.

Run with OpenROAD's Python:  openroad -python -exit pdn_connectivity.py ODB NET...
"""

import collections
import sys

import odb


def shapes_of(net):
    """(layer, x0, y0, x1, y1, group); the shapes of one via share a group."""
    shapes = []
    group = 0
    for swire in net.getSWires():
        for box in swire.getWires():
            group += 1
            if box.isVia():
                via = box.getTechVia() or box.getBlockVia()
                x, y = box.getViaXY()
                for part in via.getBoxes():
                    layer = part.getTechLayer()
                    if layer.getType() == "ROUTING":
                        shapes.append((layer.getName(), x + part.xMin(), y + part.yMin(),
                                       x + part.xMax(), y + part.yMax(), group))
            else:
                shapes.append((box.getTechLayer().getName(), box.xMin(), box.yMin(),
                               box.xMax(), box.yMax(), group))
    return shapes


def connected_groups(shapes, bucket):
    """Group number of every shape; shapes touching on a layer share a group."""
    parent = list(range(len(shapes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    vias = {}
    buckets = collections.defaultdict(list)
    for i, (layer, x0, y0, x1, y1, group) in enumerate(shapes):
        if group in vias:
            parent[find(i)] = find(vias[group])
        vias[group] = i
        for gx in range(x0 // bucket, x1 // bucket + 1):
            for gy in range(y0 // bucket, y1 // bucket + 1):
                for j in buckets[(layer, gx, gy)]:
                    _, a0, b0, a1, b1, _ = shapes[j]
                    if x0 <= a1 and a0 <= x1 and y0 <= b1 and b0 <= y1:
                        parent[find(i)] = find(j)
                buckets[(layer, gx, gy)].append(i)
    return [find(i) for i in range(len(shapes))]


def main(odb_path, nets):
    db = odb.dbDatabase.create()
    odb.read_db(db, odb_path)
    block = db.getChip().getBlock()
    dbu = block.getDbUnitsPerMicron()
    broken = False
    for name in nets:
        shapes = shapes_of(block.findNet(name))
        groups = connected_groups(shapes, 20 * dbu)
        sizes = collections.Counter(groups)
        main_group = sizes.most_common(1)[0][0]
        # Standard-cell rails are the met1 shapes wider than 5 um.
        rails = [
            i for i, s in enumerate(shapes) if s[0] == "met1" and s[3] - s[1] > 5 * dbu
        ]
        floating = [i for i in rails if groups[i] != main_group]
        broken = broken or bool(floating) or not rails
        print(
            f"{name}: {len(shapes)} shapes in {len(sizes)} connected groups, largest "
            f"{sizes[main_group] / len(shapes):.1%}; {len(rails)} rail segments, "
            f"{len(floating)} not on the main grid"
        )
        others = sorted(
            (group for group in sizes if group != main_group), key=sizes.get, reverse=True
        )
        for group in others[:5]:
            members = [s for s, g in zip(shapes, groups) if g == group]
            layers = ",".join(sorted({s[0] for s in members}))
            print(
                f"  separate group on {layers}: x {min(s[1] for s in members) / dbu:.1f}"
                f"..{max(s[3] for s in members) / dbu:.1f} um, y "
                f"{min(s[2] for s in members) / dbu:.1f}"
                f"..{max(s[4] for s in members) / dbu:.1f} um"
            )
    print("RESULT: " + ("rails are NOT all connected" if broken else
                        "every standard-cell rail is connected"))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
