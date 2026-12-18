import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/skeletal-hero"))
from approval import body_instances, verify_body_paths
from reference import MASTER, Movie, load_actions, pose


class BodyPaths(unittest.TestCase):
    def test_hit3_same_symbol_swap(self):
        _, cfg = load_actions()
        movie = Movie(MASTER.read_bytes())
        outer = movie.timeline(movie.classes[cfg["heroes"]["wukong"]["outer_class"]])
        body, = [o for o in outer.frames[outer.labels["hit3"]-1] if o.name == "body"]
        frames = []
        for f in range(1, len(movie.timeline(body.symbol).frames)+1):
            nodes = pose(movie, body.symbol, f, f-1, 1, 1, [])
            entries = [dict(path=p, symbol=s, role="body") for p, s in body_instances(nodes)]
            frames.append(dict(frame=f, entries=entries))
        name = "wukong/hit3"
        data = {"actions": {name: {"frames_data": frames}}}
        verify_body_paths([name], data, cfg)
        a, b, c = [e for e in frames[0]["entries"] if e["symbol"] == 245]
        self.assertEqual([a["path"], b["path"], c["path"]], ["112/1", "114/1", "116/1"])
        a["path"], b["path"] = b["path"], a["path"]
        with self.assertRaisesRegex(ValueError, "hit3 frame 1.*112/1.*114/1.*got.*114/1.*112/1"):
            verify_body_paths([name], data, cfg)
