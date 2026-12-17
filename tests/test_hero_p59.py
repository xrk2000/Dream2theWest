"""Regression checks for P5.9 and the walk replay boundary."""
from copy import deepcopy
from itertools import groupby
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools/skeletal-hero"))
from reference import config_hashes, load_actions, Movie, MASTER
from review_evidence import check_inheritance
from audit import source_order
from tools.swf_rig.movie import Instance
from tools.swf_rig.scene import Node


def walk_span(clips, predecessor):
    runs = [(name,len(list(items))) for name,items in groupby(clips)]
    positions = [i for i,(name,_) in enumerate(runs) if name=="walk"]
    if len(positions)!=1:
        raise ValueError(runs)
    i = positions[0]
    if not 0 < i < len(runs)-1 or runs[i-1][0]!=predecessor or runs[i+1][0]!="wait":
        raise ValueError(runs)
    start = sum(n for _,n in runs[:i])
    return start,start+runs[i][1]


class P59(unittest.TestCase):
    def test_config_scope(self):
        _, cfg = load_actions()
        old = config_hashes(cfg,["wukong/walk"])
        actions = cfg["heroes"]["wukong"]["actions"]
        actions["wait"]["feet"][0] += 20
        self.assertEqual(old,config_hashes(cfg,["wukong/walk"]))
        actions["walk"]["feet"][0] += 20
        self.assertNotEqual(old,config_hashes(cfg,["wukong/walk"]))
        before = config_hashes(cfg,["wukong/wait"])
        actions["wait"]["preview_crop"][0] += 1
        self.assertNotEqual(before,config_hashes(cfg,["wukong/wait"]))
        with self.assertRaises(ValueError):
            config_hashes(cfg,["wukong/walk","tangseng/wait"])

    def test_expected_order_uses_only_source(self):
        movie = Movie(MASTER.read_bytes())
        nodes = [Node(Instance(i,sid,1),None) for i,sid in enumerate([453,204,453],1)]
        self.assertEqual(list(source_order(nodes,1,1,movie)),["body/453","body/453"])

    def test_review_drift(self):
        old = {1:dict(errors=["review_over32"],source_sha256="a",draw_sha256="b",
                      over32=2101,mirror=0)}
        check_inheritance(old,deepcopy(old))
        for field in ("source_sha256","draw_sha256","over32","mirror"):
            changed = deepcopy(old)
            changed[1][field]="changed"
            with self.assertRaises(ValueError):
                check_inheritance(old,changed)
        with self.assertRaises(ValueError):
            check_inheritance(old,{2:old[1]})

    def test_actual_predecessor(self):
        self.assertEqual(walk_span(["jump3","wait","walk","walk","wait"],"wait"),(2,4))
        for seq in (["walk","wait"],["hurt","walk","wait"],["wait","walk"],
                    ["wait","walk","wait","walk","wait"]):
            with self.assertRaises(ValueError):
                walk_span(seq,"wait")
