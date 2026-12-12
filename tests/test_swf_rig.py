"""Small SWF fixtures for the offline converter. No Java, Node or display required."""
import math
import struct
import unittest
import zlib

from tools.swf_rig.movie import Instance, Matrix, Movie, Reader, parse_timeline, place
from tools.swf_rig.project import bone_motion, decompose
from tools.swf_rig.render import Compiler, marker, matrix_bytes, packed, placement, signed, tag, ui
from tools.swf_rig.scene import (Node, SWF_ROOT, auto_groups, discover, group_frames, resolve,
                                sample, split)


def sprite(sid, *frames):
    return tag(39, ui(sid) + ui(len(frames)) + b"".join(f + tag(1) for f in frames) + tag(0))


def fixture(compressed=True):
    # root frame 2 introduces a one-frame wrapper containing a 3-frame clip.
    # Root frame 3 moves it, frame 5 re-places it, frame 6 removes it.
    body = packed(signed([-40, 400, 0, 400])) + ui(24*256) + ui(1)
    body += tag(76, ui(1) + ui(4) + b"Class\0") + tag(82, b"ignored")
    body += marker(1)
    body += sprite(2, placement(Instance(1, 1, 1, Matrix(x=1))), b"", b"")
    body += sprite(3, placement(Instance(8, 2, 1)))
    body += sprite(4, tag(43, b"start\0"), placement(Instance(9, 3, 2, Matrix(x=7))),
                   tag(26, b"\x05" + ui(9) + matrix_bytes(Matrix(a=2, d=2, x=10))), b"",
                   tag(26, b"\x03" + ui(9) + ui(3)), tag(28, ui(9)))
    body += tag(1) + tag(0)
    header = (b"CWS" if compressed else b"FWS") + bytes([11]) + struct.pack("<I", 8+len(body))
    return header + (zlib.compress(body) if compressed else body)


def recipe(movie):
    return dict(schema=1, sha256=movie.sha256, sprite=4, frames=6, source_frames=6,
                anchor=[20, 10], shift=[-1, 0], body=Matrix(x=1).values(),
                frame_map=list(range(1, 7)), clocks={}, expand=[], canvas=[60, 60], fps=24,
                groups=[dict(name="fx", paths=["9"], motion=False)])


class SwfRigTest(unittest.TestCase):
    def test_headers_bounds_and_label(self):
        for compressed in (True, False):
            raw = fixture(compressed)
            m = Movie(raw)
            self.assertEqual(m.stage, (-2, 20, 0, 20))
            self.assertEqual(m.timeline(m.classes["Class"]).labels, {"start": 1})
            self.assertTrue(m.warnings)
            with self.assertRaises(ValueError):
                Movie(raw[:-1])
        with self.assertRaises(ValueError):
            Movie(b"ZWS" + fixture()[3:])
        with self.assertRaises(ValueError):
            parse_timeline(ui(1) + ui(2) + tag(1) + tag(0), set())

    def test_place_object_three_and_inheritance(self):
        # PO3 has TWO flag bytes before depth, including a filter-list flag.
        obj = place(70, b"\x02\x01" + ui(1) + ui(106) + b"\0", {}, 7, set())
        self.assertEqual((obj.depth, obj.symbol, obj.born), (1, 106, 7))
        move = place(26, b"\x05" + ui(1) + matrix_bytes(Matrix(x=-.25)), {1: obj}, 8, set())
        self.assertEqual((move.born, move.matrix.x, move.filters), (7, -.25, b"\0"))
        repl = place(26, b"\x03" + ui(1) + ui(152), {1: move}, 26, set())
        self.assertEqual((repl.symbol, repl.born, repl.matrix), (152, 26, move.matrix))
        with self.assertRaises(ValueError):
            place(26, b"\x01" + ui(9), {}, 1, set())

    def test_color_mask_and_filter_roundtrip(self):
        obj = Instance(3, 1, 1, Matrix(x=-.15), color=b"\x00", ratio=ui(53), mask=7,
                       filters=b"\x01\x01" + bytes(9), blend=1, opaque=bytes(4))
        self.assertEqual(place(70, placement(obj)[6:], {}, 1, set()), obj)

    def test_matrix_roundtrip_and_reflected_angular_decomposition(self):
        for m in (Matrix(), Matrix(-1.5, .25, .75, 2, -2.25, 31),
                  Matrix(0, 1, -1, 0, -8, -16), Matrix(1, .25, -.5, .75)):
            self.assertEqual(Reader(matrix_bytes(m)).matrix(), m)
            p = decompose(m, 100)
            a = math.radians(p["rotation"])
            b = math.radians(p["rotation"]+90+p["shear_y"])
            values = [math.cos(a)*p["scale_x"], -math.sin(a)*p["scale_x"],
                      -math.cos(b)*p["scale_y"], math.sin(b)*p["scale_y"], p["x"], 100-p["y"]]
            for actual, expected in zip(values, m.values()):
                self.assertAlmostEqual(actual, expected)
        with self.assertRaises(ValueError):
            decompose(Matrix(a=0), 100)

    def test_child_advances_in_stationary_wrapper_and_restarts(self):
        movie = Movie(fixture())
        frames, trace = sample(movie, recipe(movie))
        self.assertEqual([row[0].children[0].frame if row else None for row in frames],
                         [None, 1, 2, 3, 1, None])
        self.assertEqual(trace[2]["nodes"][-1]["world"], [2, 0, 0, 2, 32, 10])
        self.assertEqual(frames[4][0].item.matrix.x, 10)
        self.assertEqual(frames[4][0].item.born, 5)

    def test_clock_override_hold_freeze_hide(self):
        m = Movie(fixture())
        p = recipe(m)
        p["clocks"] = {"9/8@2": dict(mode="hold", offset=2)}
        p["hide"] = ["9/8/1@1"]
        frames, detail = sample(m, p)
        self.assertEqual(frames[3][0].children[0].frame, 3)
        self.assertFalse(detail[1]["nodes"][-1]["visible"])
        self.assertEqual(resolve(m, 4, 4, {"9": dict(mode="freeze")})[0].children[0].frame, 1)
        with self.assertRaises(ValueError):
            resolve(m, 4, 4, {"9/8": dict(mode="freeze", offset=3)})

    def test_stale_plan_rejected(self):
        m = Movie(fixture())
        for change in (dict(sha256="changed"), dict(frame_map=[]), dict(frame_map=[0]*6),
                       dict(expand=["9/8"]), dict(hide=["3"]), dict(clocks={"1": {}})):
            with self.assertRaises(ValueError):
                sample(m, dict(recipe(m), **change))

    def test_mask_and_draw_order(self):
        nodes = [Node(Instance(d, 1, 1, mask=3 if d == 1 else 0), None) for d in (1, 2, 3, 6)]
        groups = auto_groups(split(nodes, []), [])
        self.assertEqual([g["paths"] for g in groups], [["1", "2", "3"], ["6"]])
        p = dict(groups=groups, expand=[])
        self.assertEqual([len(row) for row in next(group_frames(p, [nodes]))], [3, 1])
        for bad in (groups[::-1], groups[:1], groups + groups,
                    [dict(g, paths=[str(i)], name=str(i)) for i, g in enumerate(groups*2, 1)]):
            with self.assertRaises(ValueError):
                list(group_frames(dict(p, groups=bad), [nodes]))
        with self.assertRaises(ValueError):
            list(split([Node(Instance(1, 1, 1, blend=3), 1)], ["1"]))

    def test_blend_needs_single_path_group(self):
        # 混合层必须独占一组：组轨道单独烘焙，运行时按 slot 混合合成到场景。
        nodes = [Node(Instance(1, 1, 1, blend=8), None), Node(Instance(2, 1, 1), None)]
        good = [dict(name="glow", paths=["1"], motion=False),
                dict(name="body", paths=["2"], motion=False)]
        layers = next(group_frames(dict(groups=good, expand=[]), [nodes]))
        self.assertEqual([len(row) for row in layers], [1, 1])
        bad = [dict(name="all", paths=["1", "2"], motion=False)]
        with self.assertRaises(ValueError):
            list(group_frames(dict(groups=bad, expand=[]), [nodes]))

    def test_inert_document_and_motion(self):
        m = Movie(fixture())
        p = recipe(m)
        p["expand"] = ["9"]
        p["groups"] = [dict(name="part", paths=["9/8"], motion=True)]
        frames, _ = sample(m, p)
        raw, tracks, motions = Compiler(m).build(p, frames)
        out = Movie(raw)
        self.assertFalse(out.classes or out.warnings)
        self.assertEqual(len(tracks), 2)
        for sid, sequence in tracks.items():
            self.assertEqual(len(out.timeline(sid).frames), max(filter(None, sequence))+1)
            self.assertIsNone(sequence[0])
        self.assertEqual(list(tracks.values())[1], [None, 1, 1, 1, 1, None])
        setup, curves = bone_motion(motions[0], 60, 24)
        self.assertEqual((setup["x"], setup["y"]), (27, 50))
        self.assertEqual(curves["scale"][-1]["value"], [2, 2])
        self.assertEqual(curves["translate"][-1]["value"], [3, 0])

    @unittest.skipUnless((SWF_ROOT / "母带/怪物/Monster2_v4.swf").is_file(), "local SWF masters")
    def test_monster_11_nested_timing(self):
        movie, plan = discover("monster/11/hit2")
        self.assertEqual((plan["outer"], plan["sprite"], plan["frames"]), (202, 153, 47))
        _, details = sample(movie, plan)
        def layer(frame, path):
            return next(n for n in details[frame-1]["nodes"] if n["path"] == path)
        self.assertEqual(layer(7, "1")["symbol"], 106)
        self.assertEqual(layer(13, "26/1")["frame"], 7)
        self.assertEqual(layer(26, "26")["symbol"], 152)
        self.assertEqual(layer(26, "26/1")["frame"], 1)
        self.assertEqual(layer(47, "26/1")["frame"], 6)
