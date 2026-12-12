"""Bounded SWF reader. Matrix convention: (a*x+c*y+tx, b*x+d*y+ty), pixels."""
from dataclasses import dataclass, field, replace
import hashlib
import struct
import zlib


def check(ok, message):
    if not ok:
        raise ValueError(message)


class Reader:
    def __init__(self, data):
        self.data = data
        self.bit = 0

    def bits(self, n, signed=False):
        check(self.bit + n <= 8 * len(self.data), "Truncated bit field")
        value = 0
        for _ in range(n):
            value = (value << 1) | ((self.data[self.bit // 8] >> (7-self.bit % 8)) & 1)
            self.bit += 1
        if signed and n and value >> (n - 1):
            value -= 1 << n
        return value

    @property
    def pos(self):
        return (self.bit + 7) // 8

    def take(self, n):
        start = self.pos
        check(0 <= n <= len(self.data) - start, f"Truncated record at {start}")
        self.bit = (start + n) * 8
        return self.data[start:start+n]

    def number(self, size=2):
        return int.from_bytes(self.take(size), "little")

    def string(self):
        n = self.data.index(b"\0", self.pos) - self.pos
        return self.take(n + 1)[:-1].decode("utf8", "replace")

    def rect(self):
        n = self.bits(5)
        return tuple(self.bits(n, True) / 20 for _ in range(4))

    def matrix(self):
        a, d, b, c = 1, 1, 0, 0
        if self.bits(1):
            n = self.bits(5)
            a, d = (self.bits(n, True) / 65536 for _ in range(2))
        if self.bits(1):
            n = self.bits(5)
            b, c = (self.bits(n, True) / 65536 for _ in range(2))
        n = self.bits(5)
        return Matrix(a, b, c, d, self.bits(n, True)/20, self.bits(n, True)/20)

    def color(self, alpha):
        start = self.pos
        self.bit = start * 8
        add, mult, size = self.bits(1), self.bits(1), self.bits(4)
        self.bits((add + mult) * size * (4 if alpha else 3))
        return self.data[start:self.pos]

    def filters(self):
        start = self.pos
        for _ in range(self.number(1)):
            kind = self.number(1)
            if kind in (4, 7):
                self.take(5*self.number(1) + 19)
            elif kind == 5:
                self.take(13 + 4*self.number(1)*self.number(1))
            else:
                size = {0: 23, 1: 9, 2: 15, 3: 27, 6: 80}.get(kind)
                check(size is not None, f"Unknown filter {kind}")
                self.take(size)
        return self.data[start:self.pos]


@dataclass(frozen=True)
class Matrix:
    a: float = 1
    b: float = 0
    c: float = 0
    d: float = 1
    x: float = 0
    y: float = 0

    def __matmul__(self, r):
        return Matrix(self.a*r.a+self.c*r.b, self.b*r.a+self.d*r.b,
                      self.a*r.c+self.c*r.d, self.b*r.c+self.d*r.d,
                      self.x+self.a*r.x+self.c*r.y, self.y+self.b*r.x+self.d*r.y)

    def values(self):
        return [self.a, self.b, self.c, self.d, self.x, self.y]


@dataclass(frozen=True)
class Instance:
    depth: int
    symbol: int
    born: int
    matrix: Matrix = Matrix()
    name: str = ""
    color: bytes = b""
    ratio: bytes = b""
    mask: int = 0
    filters: bytes = b""
    blend: int = 0
    visible: bool = True
    opaque: bytes = b""


def records(data, offset=0):
    r = Reader(data)
    r.take(offset)
    while r.pos < len(data):
        header = r.number()
        code, size = header >> 6, header & 63
        yield code, r.take(r.number(4) if size == 63 else size)
        if code == 0:
            return
    raise ValueError("Missing End tag")


def place(code, payload, active, frame, warnings):
    r = Reader(payload)
    if code == 4:
        symbol, depth = r.number(), r.number()
        obj = Instance(depth, symbol, frame, r.matrix())
        check(r.pos == len(payload), "PlaceObject1 RGB transform needs conversion")
        return obj
    flags = r.number(1)
    extra = r.number(1) if code == 70 else 0
    depth = r.number()
    moving, has_symbol = flags & 1, flags & 2
    if extra & 8 or (extra & 16 and has_symbol):
        r.string()
    old = active.get(depth) if moving else None
    check(not moving or old, f"Move at empty depth {depth} frame {frame}")
    check(has_symbol or old, f"Missing symbol at depth {depth} frame {frame}")
    symbol = r.number() if has_symbol else old.symbol
    current = old or Instance(depth, symbol, frame)
    if has_symbol:
        current = replace(current, symbol=symbol, born=frame)
    updates = {}
    if flags & 4:
        updates["matrix"] = r.matrix()
    if flags & 8:
        updates["color"] = r.color(True)
    if flags & 16:
        updates["ratio"] = r.take(2)
    if flags & 32:
        updates["name"] = r.string()
    if flags & 64:
        updates["mask"] = r.number()
    if extra & 1:
        updates["filters"] = r.filters()
    if extra & 2:
        updates["blend"] = r.number(1)
    if extra & 4:
        r.take(1)  # bitmap cache hint
    if extra & 32:
        updates["visible"] = bool(r.number(1))
    if extra & 64:
        updates["opaque"] = r.take(4)
    if flags & 128:
        warnings.add("Clip actions ignored")
    else:
        check(r.pos == len(payload), f"Unparsed PlaceObject bytes at depth {depth}")
    return replace(current, **updates)


@dataclass
class Timeline:
    frames: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)


def parse_timeline(payload, warnings):
    r = Reader(payload)
    sprite, count = r.number(), r.number()
    active = {}
    timeline = Timeline()
    for code, data in records(payload, 4):
        frame = len(timeline.frames) + 1
        if code in (4, 26, 70):
            item = place(code, data, active, frame, warnings)
            active[item.depth] = item
        elif code in (5, 28):
            reader = Reader(data)
            if code == 5:
                reader.number()
            active.pop(reader.number(), None)
        elif code == 43:
            label = Reader(data).string()
            check(label not in timeline.labels, f"Duplicate label {label} in {sprite}")
            timeline.labels[label] = frame
        elif code == 1:
            timeline.frames.append(tuple(active[k] for k in sorted(active)))
        elif code in (12, 59):
            warnings.add(f"Sprite {sprite}: frame scripts ignored")
        elif code == 94:
            raise ValueError(f"PlaceObject4 in sprite {sprite} is unsupported")
    check(len(timeline.frames) == count and count > 0, f"Sprite {sprite}: invalid ShowFrame count")
    return timeline


# Dictionary records copied to the rendering document. Exclude scripts and scene controls.
DEFINITIONS = {2, 6, 7, 10, 11, 14, 20, 21, 22, 32, 33, 34, 35, 36, 37, 39,
               46, 48, 60, 75, 83, 84, 87, 90, 91}


class Movie:
    def __init__(self, raw):
        self.sha256 = hashlib.sha256(raw).hexdigest()
        check(raw[:3] in (b"FWS", b"CWS") and len(raw) >= 8, "Need decrypted FWS/CWS")
        self.version = raw[3]
        size = int.from_bytes(raw[4:8], "little") - 8
        check(0 < size <= 256 * 1024**2, "Bad or excessive SWF length")
        if raw[:3] == b"CWS":
            decoder = zlib.decompressobj()
            data = decoder.decompress(raw[8:], size+1)
            check(decoder.eof, "Incomplete or oversized CWS stream")
        else:
            data = raw[8:]
        check(len(data) == size, "Uncompressed length mismatch")
        r = Reader(data)
        self.stage = r.rect()
        self.fps = r.number()/256
        r.number()
        self.defs, self.classes, self.cache = {}, {}, {}
        self.warnings = set()
        self.dictionary = []
        for code, payload in records(data, r.pos):
            if code in DEFINITIONS:
                sid = Reader(payload).number()
                check(sid not in self.defs, f"Duplicate symbol {sid}")
                self.defs[sid] = code, payload
                if code in (2, 6, 20, 21, 22, 32, 35, 36, 46, 83, 84, 90):
                    self.dictionary.append((code, payload))
            elif code == 8:  # JPEGTables
                self.dictionary.append((code, payload))
            elif code in (56, 76):
                names = Reader(payload)
                for _ in range(names.number()):
                    symbol = names.number()
                    self.classes[names.string()] = symbol
            elif code in (12, 59, 72, 82):
                self.warnings.add("Declarative timeline only. ActionScript is not executed.")

    def timeline(self, sid):
        if sid not in self.cache:
            code, payload = self.defs[sid]
            check(code == 39, f"Symbol {sid} is not a sprite")
            self.cache[sid] = parse_timeline(payload, self.warnings)
        return self.cache[sid]
