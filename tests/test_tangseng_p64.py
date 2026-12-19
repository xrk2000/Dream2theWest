"""Separate hero roots, deterministic fallback and independent SWF inputs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pygame

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools/skeletal-hero"))
from tangseng import (MASTER, PAPER, Movie, inventory, save, sha, source_pose,
                      sync_index)
from game.skeletal_hero import SkeletalHeroRegistry, HeroEntryError


class MasterTests(unittest.TestCase):
    def test_nested_mapping(self):
        movie = Movie(MASTER.read_bytes())
        with patch("tangseng.save") as writer:
            actions,pairs,_ = inventory(movie,Path("."))
        self.assertEqual(sum(a["frames"] for a in actions.values()),311)
        self.assertEqual(len(pairs),48)
        bands = writer.call_args_list[1].args[1]
        self.assertEqual(sum(len(a["bands"]) for a in bands.values()),34)
        self.assertEqual(bands["jump2"]["frames"][0]["slots"][0][0],"1/5")
        self.assertEqual(bands["hit4"]["frames"][9]["outer"][0][0],"44")
        self.assertEqual(actions["jump1"]["feet"],[-8,46])

    def test_sync(self):
        self.assertIsNone(sync_index(dict(kind="window",min=4,offset=3),3))
        self.assertEqual(sync_index(dict(kind="window",min=4,offset=3),4),1)
        self.assertIsNone(sync_index(dict(kind="hidden_above",max=3),4))
        self.assertEqual(sync_index(dict(kind="hidden_above",max=3),3),3)

    def test_wait_cloth6_preserves_repeated_hood_bind(self):
        from tangseng import build
        movie = Movie(MASTER.read_bytes())
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            actions, _, doll = inventory(movie, root)
            with patch("tangseng.render_art", return_value={}):
                build(movie, root, actions, [(6, 1)], doll, ["wait"])
            data = json.loads((root/"hero_actions.json").read_bytes())
        rows = data["actions"]["tangseng/wait"]["frames_data"]
        keys = set()
        for row in rows[62:]:
            parts = {e["part"]: e for e in row["entries"] if e["part"]}
            self.assertNotIn("cloth810", parts)
            self.assertEqual(parts["cloth755"]["inner"], 6)
            sleeve = parts["cloth749"]
            self.assertEqual(sleeve["inner"], 3)
            self.assertIn("bind", sleeve)
            self.assertEqual(sleeve["world"][:4], [1,0,0,1])
            keys.add(sleeve["art"])
        self.assertEqual(len(keys), 1)

    def test_source_slots(self):
        movie = Movie(MASTER.read_bytes())
        doll = json.loads(PAPER.read_bytes())["heroes"]["tangseng"]
        for c in range(1,7):
            nodes, _lm = source_pose(movie,1016,1,c,8,
                                     doll["actions"]["jump1"]["layers"][0],
                                     doll["layers"])
            ids = {n.item.symbol:n.frame for n in nodes}
            self.assertEqual(ids.get(737), c-3 if c>3 else None)
            self.assertEqual(ids.get(1014), c if c<=3 else None)
            self.assertEqual(ids[723],8)


class DualRegistry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root/"heroes.json"
        self.heroes = {}
        for hero,color in (("wukong","red"),("tangseng","green")):
            root = self.root/hero
            art = root/"attachments/one.png"
            art.parent.mkdir(parents=True)
            s = pygame.Surface((3,2),pygame.SRCALPHA)
            s.fill(color)
            pygame.image.save(s,str(art))
            item = dict(path="5",art="weapon/1",role="part",slot="weapon",value=1,
                        world=[1,0,0,1,5,0])
            act = dict(frames=1,loop=True,canvas=[32,32],anchor=[0,0],
                       source_facing=-1 if hero=="tangseng" else 1,
                       frames_data=[dict(frame=1,entries=[item])])
            name = hero+"/jump1"
            src = root/"hero_actions.json"
            save(src,dict(hero=hero,pivots="origin-measured-v1",actions={name:act},
                          attachments={"weapon/1":dict(png=art.name,sha256=sha(art),
                                                       size=[3,2],pivot=[0,0])}))
            self.heroes[hero] = dict(actions=[name],sha256=sha(src))
        save(self.index,dict(schema=1,heroes=self.heroes))

    def test_isolation_and_orientation(self):
        rig = SkeletalHeroRegistry(self.index)
        self.assertFalse(rig.errors)
        self.assertEqual(len(set(rig.png_paths())),2)
        for hero,color in (("wukong","red"),("tangseng","green")):
            name = hero+"/jump1"
            e = rig.get(name)
            self.assertEqual(e.sample(1,1,2)[1],[])
            for side in (-1,1):
                target = pygame.Surface((32,32),pygame.SRCALPHA)
                rig.draw(name,1,1,1,target,16,16,side)
                x = 21 if (side>0)==(hero=="wukong") else 8
                self.assertEqual(target.get_at((x,16)),pygame.Color(color))

    def test_damaged_art_isolated(self):
        (self.root/"tangseng/attachments/one.png").write_bytes(b"bad")
        rig = SkeletalHeroRegistry(self.index)
        self.assertIsNone(rig.get("tangseng/jump1"))
        self.assertIsNotNone(rig.get("wukong/jump1"))
        self.assertTrue(rig.errors)

    def test_changed_manifest(self):
        (self.root/"tangseng/hero_actions.json").write_text("{}")
        rig = SkeletalHeroRegistry(self.index)
        self.assertEqual(set(rig.entries),{"wukong/jump1"})

    def test_cross_hero(self):
        self.heroes["tangseng"]["actions"] = ["wukong/jump1"]
        self.index.write_text(json.dumps(dict(schema=1,heroes=self.heroes)))
        with self.assertRaises(HeroEntryError):
            SkeletalHeroRegistry(self.index)
