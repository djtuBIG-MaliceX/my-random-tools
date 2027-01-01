"""Milan bank format — parser, renderer and author for Hypersonic 2 content banks.

Reverse-engineered from Hypersonic.dll (sub_10019290 parse, sub_10019920 name
resolve, sub_1001A700 lazy sample load, sub_10083A50/56800 chunk decrypt) plus
round-trip validation over the shipped content.

FILE LAYOUT (all little-endian; "blob" = file[0x58 .. 0x58+x54)):

  [0x00..0x2E] magic, 47B NUL-terminated text:
       "Milan Bank file %c%03d.0 Copyright (c)20XX Wizoo"
       Tunings use "Hypersonic bank T%03d.0 ...".  Loader checks only:
       B[0] in {M,H}, B[1] in {i,y}, B[2] in {l,p}, B[0x29]=='W'.
  [0x2F]    u8   0x1A constant
  [0x30]    u8   category: Patches=1 Samples=2 Wavetables=3 Tunings=4
                 Drawbars=5 Phrases=6          (obj field +0x430)
  [0x31]    u8   0
  [0x32]    u8   variant: 0=plain, 13=obfuscated (loader enforces <=20; +0x44C)
  [0x34..53] zeros (kept raw)
  --- blob starts at file offset 0x58 ---
  [0x54]    u32  x54: blob byte count. Block region starts at file x54+0x58.
  [0x58]    u32  cnt: program count                      (blob+0)
  [0x5C]    u32  16 + 48*cnt: end of entry array         (blob+4)
  [0x60]    u32  E: string-table end, blob-relative (abs = 88+E)   (blob+8)
  [0x64]    u32  X: slot count = 1 + sample-pair count   (blob+12)
  entries: cnt x 48B at file 0x68+48*k (blob+16):
      +0x00 u32 A_k: name offset. Program k's displayed name TEXT is at
             file (0x69 + 48*cnt + A_k).  A_0 doubles as the u32 at file
             0x68.
      +0x04 u32 aux: optional second string pointer (tag/alt name; same base
             formula). Zero in all Samples banks, set in some Patches.
      +0x18..+0x23 zeros (loader clears +0x18/+0x1C).
      +0x10 u32 off: file offset of this program's layer block (encoded, see below)
      +0x14 u32 sz:  block size in bytes (encoded)
      +0x18..0x23 zeros (loader clears +0x18/+0x1C)
      Note: entry k's +0x30 (= rec record's +0x20) is A_{k+1}: the A-array and
      the rec records interleave in one 48B-stride array.
  strings: from file (0x68+48*cnt + gap) to abs end se=88+E, where the gap is
      a 4-byte zero u32 (Samples/Patches/Phrases/Drawbars; an "A_cnt" sentinel
      position) or a 2-byte zero (Tunings/Wavetables). The loader never walks
      this table — A_k/aux are absolute, so the start may vary:
      repeated [u8 len][ascii bytes][NUL].  Program names are a subset;
      extra strings (sample tags, version ids) also live here.  Which string is
      program k's name = whatever A_k points at.
  slot table: X x 32B at [se, se+32X):
      slot#0: dummy — +8 = u32 0xFF; +28 = u32 1 in non-Samples categories,
      0 in Samples banks; rest zero.
      slot#k (1..X-1): +0 u32 handle(0 on disk), +4 u32 0,
                       +8 u32 audio offset (encoded), +12 u32 audio size (encoded),
                       +16..+31 zeros.
      Slots tile the audio region contiguously; se+32X (+ any gap_raw) == x54+0x58.
  blocks: pool of 64-byte layer sub-records at file [x54+0x58, first-audio-off).
      rec.off/sz locate each program's slice (may overlap/gap — shared layers).
      Optional "gap_raw" between slot table and pool exists (Grand Pianos: 285KB
      of periodic legacy data) — preserved opaquely.
  Some banks (Grand Pianos, Drawbars, some Patches) wrap each rec block in a
      "SyncrosoftContentHeader"-prefixed encrypted chunk instead of plain subs.
  audio: chunks at slots' [off, off+sz); contiguous from the first pair's off.
      Each chunk starts with a 16-byte sample header:
        +0x00 u32 compression/tag (zero = uncompressed)
        +0x04 u32 frame count
        +0x08 u32 sample rate
        +0x0C u8 channels (1=mono, 2=stereo)
        +0x0D u8 format (2=16-bit PCM)
        +0x0E..0F zero for uncompressed audio
      The payload follows the header; shipped banks may use compressed formats.
      Authored samples use uncompressed mono 16-bit PCM at 44100 Hz. In Samples
      banks the chunks tile to EOF; Patches/Drawbars may carry further opaque
      tail data after them (e.g. "StSS" patch chunks, title strings).

SUB-RECORD (64B layer description):
  +0x00 u8 velLo      velocity range low   (u8s: velLo, keyLo, velHi, keyHi)
  +0x01 u8 keyLo      key range low   (key zones split the keyboard between layers)
  +0x02 u8 velHi      velocity range high
  +0x03 u8 keyHi      key range high
  +0x04 u32 c         root-pitch param: MIDI-ish note for pitched banks
                      (drum banks store per-sample constants, meaning unclear)
  +0x08 u32 idx       sample index -> slot#idx (1-based; shared across layers)
  +0x0C u32 0
  +0x10 u32 P1        loop end, in sample frames (P2=0 for one-shots)
  +0x14 u32 P2        loop length, in sample frames
  +0x18 u64 0; +0x20 f32 0
  +0x24 f32 ~1.0 (gain-ish); +0x28 f32 0.5..~1 (curve/fade; secondary layers
        often exactly 0.5); +0x2C f32 1.0; +0x30..+0x3F zeros

Patch banks reference sample programs BY NAME (their "StSS" chunk data embeds
the name strings, e.g. "Red Noise"), so a new Samples bank becomes usable by
naming its programs in patches.

VARIANT-13 ENCODING (rec off/sz + slot off/sz):
      stored_off = ((file_off - 1) ^ 0xBADEAFFF)   [decode: (v ^ M) + 1]
      stored_sz  = (file_sz        ^ 0xDEADBEEF)

AUTHORING: build banks with variant=0 (plain). Audio payloads are mono int16 LE
PCM; author_samples_bank adds the required uncompressed sample headers.
"""
import struct

M_OFF = 0xBADEAFFF
M_SZ = 0xDEADBEEF
CHUNK_MAGIC = b"SyncrosoftContentHeader"

# category -> (magic prefix word, letter in magic)
CATS = {1: ("Milan Bank file", "P"), 2: ("Milan Bank file", "S"),
        3: ("Milan Bank file", "W"), 4: ("Hypersonic bank", "T"),
        5: ("Milan Bank file", "D"), 6: ("Milan Bank file", "H")}


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def dec_off(v, variant):
    return ((v ^ M_OFF) + 1) if variant == 13 else v


def enc_off(t, variant):
    return ((t - 1) ^ M_OFF) if variant == 13 else t


def dec_sz(v, variant):
    return (v ^ M_SZ) if variant == 13 else v


def enc_sz(t, variant):
    return (t ^ M_SZ) if variant == 13 else t


class Bank:
    """Parsed bank. `raw`-preserving fields make render() byte-exact."""

    def __init__(self):
        self.magic = b""            # 47B incl NUL
        self.cat = 2
        self.variant = 0
        self.head_tail = b""        # raw [0x34..0x54)
        self.x54 = 0
        self.cnt = 0
        self.entries = []           # [{A, off_enc, sz_raw}] stored words as-is
        self.acnt = 0               # A_cnt sentinel u32 (normally 0)
        self.str_region = b""       # raw [len][text][NUL]* strings
        self.str_gap = b""          # raw bytes between entries end and str_region
        self.slot0_raw = b""        # raw 32B dummy slot
        self.pairs = []             # [(off_enc, sz_raw)] stored words for slots 1..X-1
        self.gap = b""              # raw between slot table and block pool
        self.pool = b""             # raw block bytes [x54+0x58 .. audio start)
        self.audio = b""            # raw concatenated PCM chunks
        self.tail_raw = b""         # opaque payload after audio (or all of it)
        self.names = []             # per program: text bytes (decoded view)

    # ---------------- parsing ----------------
    @classmethod
    def parse(cls, data: bytes, fname="<mem>") -> "Bank":
        b = cls()
        b.raw = data
        N = len(data)
        assert data[0x2F] == 0x1A, f"{fname}: bad const byte"
        b.magic = data[:47]
        b.const_block = bytes(data[0x2F:0x34])   # 1A, cat, 0, variant, ?
        b.cat = data[0x30]
        assert data[0x2F] == 0x1A
        b.variant = data[0x32]
        assert b.variant <= 20, fname
        b.head_tail = data[0x34:0x54]
        b.x54 = u32(data, 0x54)
        cnt = u32(data, 0x58)
        b.cnt = cnt
        assert u32(data, 0x5C) == 16 + 48 * cnt, f"{fname}: x5c"
        E = u32(data, 0x60)
        X = u32(data, 0x64)
        b.se = E + 88                       # string-table end (abs file offset)
        # String-table start: usually e1+4 (after a zero A_cnt sentinel u32),
        # but Tunings/Wavetables put strings directly at e1. A_k offsets are
        # absolute (text(k) = 0x69+48*cnt+A_k), so either works for the loader.
        e1 = 0x68 + 48 * cnt
        def _walk(start):
            p, n = start, 0
            while p < b.se:
                L = data[p]
                if not (1 <= L < 80 and p + 2 + L <= b.se):
                    return False, n
                if not all(0x20 <= c < 0x7F for c in data[p+1:p+1+L]) \
                        or data[p + 1 + L] != 0:
                    return False, n
                p += L + 2
                n += 1
            return p == b.se, n
        sp = None
        for gap in (4, 2, 0):   # A_cnt sentinel: u32 zero (most), u16 zero (Tunings/Wavetables)
            okk, _n = _walk(e1 + gap)
            if okk:
                sp = e1 + gap
                b.str_gap = data[e1:sp]     # raw gap bytes (A_cnt sentinel or empty)
                break
        assert sp is not None, f"{fname}: strings"

        # entries (stored words preserved verbatim)
        for k in range(cnt):
            e = 0x68 + 48 * k
            b.entries.append({"A": u32(data, e), "aux": u32(data, e + 4),
                              "off_enc": u32(data, e + 0x10),
                              "sz_raw": u32(data, e + 0x14),
                              "raw48": bytes(data[e:e + 48])})
        assert all(e["A"] == u32(data, 0x68 + 48 * k) for k, e in enumerate(b.entries))
        b.acnt = u32(data, 0x68 + 48 * cnt)   # informational only

        # strings: walk raw region strictly
        b.str_region = data[sp:b.se]
        p, names_pos = 0, []
        while p < len(b.str_region):
            L = b.str_region[p]
            assert 1 <= L < 80 and p + 2 + L <= len(b.str_region), f"{fname}: str @{p}"
            txt = b.str_region[p + 1:p + 1 + L]
            assert all(0x20 <= c < 0x7F for c in txt), f"{fname}: non-ascii string"
            assert b.str_region[p + 1 + L] == 0, f"{fname}: str NUL"
            names_pos.append((sp + p, L))
            p += L + 2

        # name texts via A_k (loader formula: text = buf+x5c + A_k + 1,
        #                                buf == file@0x58 => abs = 0x69+48cnt+A_k)
        b.names = []
        for e in b.entries:
            t = 0x69 + 48 * cnt + e["A"]
            L = data[t - 1]
            if L == 0:            # A=0 programs carry an empty name
                b.names.append("")
                continue
            assert 1 <= L < 80 and t + L <= N, f"{fname}: name A={e['A']} @{t}"
            txt = data[t:t + L]
            assert all(0x20 <= c < 0x7F for c in txt) and data[t + L] == 0, \
                f"{fname}: name text @{t}"
            b.names.append(txt.decode())

        # slot table
        assert 0x68 + 48 * (cnt - 1) < b.se, fname
        b.slot0_raw = data[b.se:b.se + 32]
        assert u32(data, b.se + 8) == 0xFF, f"{fname}: slot0 marker"
        pairs = []
        for k in range(1, X):
            s = b.se + 32 * k
            pairs.append((u32(data, s + 8), u32(data, s + 12)))
            assert all(x == 0 for x in data[s:s + 8]) and \
                   all(x == 0 for x in data[s + 16:s + 32]), f"{fname}: slot{k}"
        b.pairs = pairs

        # regions: gap, pool (blocks), audio chunks, opaque tail
        blocks_start = b.x54 + 0x58
        slot_end = b.se + 32 * X
        assert blocks_start >= slot_end, f"{fname}: gap<0"
        b.gap = data[slot_end:blocks_start]
        if pairs:
            a0 = dec_off(b.pairs[0][0], b.variant)
            assert a0 >= blocks_start, f"{fname}: audio starts before pool"
            b.pool = data[blocks_start:a0]
            au = bytearray()
            prev = a0
            for i, (oe, sr) in enumerate(b.pairs):
                off, sz = dec_off(oe, b.variant), dec_sz(sr, b.variant)
                assert off == prev if i else off == a0, f"{fname}: pair {i} chain"
                au += data[off:off + sz]
                prev = off + sz
            assert len(au) == sum(dec_sz(sr, b.variant) for _, sr in pairs), fname
            b.audio = bytes(au)
            b.tail_raw = data[prev:]      # e.g. Drawbars title/chunk data
        else:
            b.pool = b""
            b.audio = b""
            b.tail_raw = data[blocks_start:]   # whole payload opaque (Patches etc.)
        return b

    # ---------------- rendering ----------------
    def render(self) -> bytes:
        cnt = self.cnt
        se = 0x68 + 48 * cnt + len(self.str_gap) + len(self.str_region)
        E = se - 88
        X = 1 + len(self.pairs)
        blocks_start = se + 32 * X + len(self.gap)
        x54 = blocks_start - 0x58

        out = bytearray()
        out += self.magic + self.const_block
        assert len(out) == 0x34
        out += self.head_tail
        assert len(out) == 0x54
        # blob header u32s live at 0x54..0x67; entries continue from blob+16.
        # x54 covers [0x58, 0x58+x54) which INCLUDES those u32s? No: blob starts
        # at 0x58; x54 = size of [entries+strings+slots+gap+pool]? Verified:
        # Noise x54=923, blocks_start=1011=923+88 -> x54 counts [0x58..blocks).
        # The five u32s at 0x54..0x67: 0x58 is blob+0. So x54 includes them:
        out += struct.pack("<I", x54)          # [0x54]
        body = bytearray()
        body += struct.pack("<I", cnt)          # [0x58] blob+0
        body += struct.pack("<I", 16 + 48 * cnt)
        body += struct.pack("<I", E)
        body += struct.pack("<I", X)
        # entries at blob+16 = file 0x68: A_0 first — write full entries
        for k in range(cnt):
            e = self.entries[k]
            if "raw48" in e:
                body += e["raw48"]
                continue
            slot = bytearray(48)
            struct.pack_into("<I", slot, 0x00, e["A"])
            if e.get("aux"):
                struct.pack_into("<I", slot, 0x04, e["aux"])
            struct.pack_into("<I", slot, 0x10, e["off_enc"])
            struct.pack_into("<I", slot, 0x14, e["sz_raw"])
            body += slot
        body += self.str_gap                     # A_cnt sentinel / alignment gap
        assert len(body) == 16 + 48 * cnt + len(self.str_gap), \
            (len(body), 16 + 48 * cnt)
        body += self.str_region
        body += self.slot0_raw
        for (oe, sr) in self.pairs:
            s = bytearray(32)
            struct.pack_into("<I", s, 8, oe)
            struct.pack_into("<I", s, 12, sr)
            body += s
        assert len(body) == 16 + 48 * cnt + len(self.str_gap) \
            + len(self.str_region) + 32 * X
        body += self.gap
        body += self.pool
        out += body
        assert len(out) == blocks_start + len(self.pool), \
            (len(out), blocks_start, len(self.pool))
        out += self.audio
        out += self.tail_raw
        return bytes(out)

    # ---------------- semantic views (for authoring/inspection) ----------------
    def subs(self, k):
        """Decoded 64B sub-records of program k (plain banks only)."""
        e = self.entries[k]
        off = dec_off(e["off_enc"], self.variant)
        sz = dec_sz(e["sz_raw"], self.variant)
        blk = self.pool[off - (self.x54 + 0x58): off - (self.x54 + 0x58) + sz] \
            if self.variant != 13 or True else b""
        out = []
        for j in range(0, sz - 63, 64):
            s = blk[j:j + 64]
            if len(s) < 64:
                break
            vl, kl, vh, kh = s[0], s[1], s[2], s[3]
            c, idx = struct.unpack_from("<II", s, 4)
            p1, p2 = struct.unpack_from("<II", s, 0x10)
            f = struct.unpack_from("<ffff", s, 0x20)
            out.append(dict(velLo=vl, keyLo=kl, velHi=vh, keyHi=kh, c=c, idx=idx,
                            P1=p1, P2=p2, f=f))
        return out


def make_sub(velLo=0, keyLo=0, velHi=127, keyHi=127, c=60, idx=1,
             P1=None, P2=None, f=(0.0, 1.0, 0.85, 1.0)):
    """One 64-byte layer sub-record with sample-frame loop positions.

    P2 is the loop length; zero selects one-shot playback. The caller passes
    (start, end) frame positions or None for one-shot.
    """
    s = bytearray(64)
    s[0], s[1], s[2], s[3] = velLo, keyLo, velHi, keyHi
    struct.pack_into("<II", s, 4, c, idx)
    p1 = 0 if P1 is None else P1
    p2 = p1 if P2 is None and P1 is not None else (0 if P2 is None else P2)
    struct.pack_into("<II", s, 0x10, p1, p2)
    struct.pack_into("<ffff", s, 0x20, *f)
    return bytes(s)


def author_samples_bank(number, samples, programs, year=2003):
    """Build a plain (variant 0) Samples bank from scratch.

    number:  bank slot number (0..127), appears in the filename and magic.
    samples: list of bytes — signed 16-bit LE mono PCM payloads without headers.
    programs: list of dicts {name: str, tag: str|None, layers: [dict]} where
      a layer dict has s = 1-based sample index plus optional overrides:
        velLo=0 keyLo=0 velHi=127 keyHi=127 c=60
        loop=(start_frame, end_frame)  -> P1=end,P2=end-start; None -> one-shot
        f=(0.0, 1.0, curve, 1.0) floats at +0x20..+0x2C
    Returns a Bank ready for .render() / open(path,'wb').
    """
    if not 0 <= number <= 127:
        raise ValueError("bank number must be in 0..127")
    b = Bank()
    b.cat = 2
    b.variant = 0
    b.cnt = len(programs)
    b.magic = ("Milan Bank file S%03d.0 Copyright (c)%d Wizoo" %
               (number, year)).encode() + b"\x00"
    assert len(b.magic) == 47, len(b.magic)
    b.const_block = bytes([0x1A, 2, 0, 0, 0])
    b.head_tail = bytes(0x54 - len(b.magic) - 5)
    cnt = len(programs)
    nsamp = len(samples)
    sample_frames = []
    for smp in samples:
        if not smp or len(smp) % 2:
            raise ValueError("samples must be nonempty signed 16-bit mono PCM")
        sample_frames.append(len(smp) // 2)

    # ---- strings: per program [tag][name]; A points at the NAME text
    strs = bytearray()
    name_texts = []          # (offset_in_strs, len)
    for pr in programs:
        if pr.get("tag"):
            t = pr["tag"].encode()
            strs += bytes([len(t)]) + t + b"\x00"
        n = pr["name"].encode()
        name_texts.append((len(strs), len(n)))
        strs += bytes([len(n)]) + n + b"\x00"
    b.str_gap = b"\x00" * 4                 # A_cnt sentinel (Samples style)
    b.str_region = bytes(strs)

    e1 = 0x68 + 48 * cnt
    S = e1 + len(b.str_gap)                 # absolute string start
    se = S + len(strs)
    b.se = se
    B = 0x69 + 48 * cnt                     # name base: text(k) = B + A_k

    # ---- pool: contiguous per-program sub blocks
    pool = bytearray()
    blocks_start = se + 32 * (1 + nsamp)     # pool begins after the slot table
    entries = [{}] * cnt if False else [dict() for _ in range(cnt)]
    pos = blocks_start
    for k, pr in enumerate(programs):
        lay = []
        for L in pr.get("layers", []):
            frames = sample_frames[L["s"] - 1]
            loop = L.get("loop")
            if loop is None:                 # P2=0 selects one-shot playback
                p1, p2 = frames - 1, 0
            else:
                start, end = loop
                if not 0 <= start < end < frames:
                    raise ValueError("loop points must be within the sample")
                p1, p2 = end, end - start   # P1=end,P2=loop length
            lay.append(make_sub(velLo=L.get("velLo", 0), keyLo=L.get("keyLo", 0),
                                velHi=L.get("velHi", 127), keyHi=L.get("keyHi", 127),
                                c=L.get("c", 60), idx=L["s"], P1=p1, P2=p2,
                                f=tuple(L.get("f", (0.0, 1.0, 0.85, 1.0)))))
        # The loader walks 64-byte records until it sees a first word at or
        # above 0x7F7F0000. Single-note SFZ regions otherwise have no such
        # record, so add the same dummy terminator used by shipped banks.
        # Hypersonic walks these records in order and stops after the first
        # record whose first dword reaches 0x7F7F0000.  Shipped banks keep
        # them sorted by key range and velocity so the stop marker is last.
        lay.sort(key=lambda r: (r[1], r[3], r[0], r[2]))
        if not lay or struct.unpack_from("<I", lay[-1], 0)[0] < 0x7F7F0000:
            lay.append(make_sub(velLo=0, keyLo=127, velHi=127, keyHi=127,
                                c=0, idx=0, P1=0, P2=0))
        blk = b"".join(lay)
        entries[k]["off"] = pos
        entries[k]["sz"] = len(blk)
        pool += blk
        pos += len(blk)

    b.entries = [{"A": 0, "aux": 0,
                  "off_enc": entries[k]["off"], "sz_raw": entries[k]["sz"]}
                 for k in range(cnt)]
    # A_k = text position of name k minus B; text(k) is inside str_region:
    for k in range(cnt):
        text_file = S + name_texts[k][0] + 1     # +1 skips len byte
        b.entries[k]["A"] = text_file - B

    # ---- slot table + audio
    b.slot0_raw = bytearray(32)
    struct.pack_into("<I", b.slot0_raw, 8, 0xFF)
    b.slot0_raw = bytes(b.slot0_raw)
    pairs = []
    au = bytearray()
    aoff = pos                                  # audio starts after pool
    for smp, frames in zip(samples, sample_frames):
        # Uncompressed mono PCM slot: tag=0, frame count, rate, channels,
        # 16-bit format, reserved bytes. The payload follows this header.
        header = struct.pack("<III", 0, frames, 44100) + bytes([1, 2, 0, 0])
        chunk = header + bytes(smp)
        pairs.append((aoff, len(chunk)))
        au += chunk
        aoff += len(chunk)
    b.pairs = pairs
    b.gap = b""
    b.pool = bytes(pool)
    b.audio = bytes(au)
    b.tail_raw = b""
    return b


# ---------------- round-trip CLI ----------------
def roundtrip(path, verbose=False):
    d = open(path, "rb").read()
    try:
        b = Bank.parse(d, path)
    except AssertionError as e:
        return ("parse", str(e))
    r = b.render()
    if r != d:
        # locate first difference
        i = next((i for i in range(min(len(r), len(d))) if r[i] != d[i]),
                 min(len(r), len(d)))
        return ("diff", f"len {len(r)} vs {len(d)}, first diff @{i:#x}: "
                        f"{r[i:i+8].hex(' ')} vs {d[i:i+8].hex(' ')}")
    if verbose:
        print(f"  OK {path} cnt={b.cnt} X={1+len(b.pairs)} var={b.variant}")
    return None


def _tone(n, fn):
    """n int16 samples; fn(t in [0,1)) -> float [-1,1). Harmonic sums loop."""
    import math
    out = bytearray()
    for i in range(n):
        t = i / n
        v = max(-1.0, min(1.0, fn(t)))
        out += struct.pack("<h", int(v * 32767))
    return bytes(out)


def demo_bank():
    """Synthesize a small demonstration Samples bank: two seamless harmonic
    loops and a decaying kick."""
    import math
    N = 22050                                  # ~0.5 s at 44.1 kHz
    def harmonics(harms, decay=0.0):
        def f(t):
            v = sum(a * math.sin(2 * math.pi * h * t + ph)
                    for h, a, ph in harms)
            return v * (1 - decay * t) if decay else v
        return f
    loopA = _tone(N, harmonics([(h, 1.0 / h ** 0.7, h * 1.3) for h in range(1, 49)]))
    loopB = _tone(N, harmonics([(h, 0.8 / h ** 0.5, 2 * h) for h in range(1, 33)]))
    # kick: 0.25 s decaying sine sweep (cumulative phase), int16 mono
    sr = 44100
    kickN = sr // 4
    ph, kb = 0.0, bytearray()
    for i in range(kickN):
        t = i / sr
        f = 46 + 130 * math.exp(-t * 30)          # pitch drop
        ph += 2 * math.pi * f / sr
        env = math.exp(-t * 8.5) * (1 - math.exp(-t * 700))
        v = env * math.sin(ph)
        kb += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
    kickpcm = bytes(kb)
    samples = [loopA, loopB, kickpcm]
    programs = [
        {"name": "Demo Loop A", "layers": [{"s": 1, "loop": (0, N - 2)}]},
        {"name": "Demo Loop B", "layers": [
            {"s": 2, "c": 60, "loop": (0, N - 2)},
            {"s": 2, "c": 72, "velLo": 0, "keyLo": 60, "f": (0.0, 1.0, 0.5, 1.0)},
        ]},
        {"name": "Demo Kick", "layers": [{"s": 3, "c": 36}]},
        {"name": "Demo Stack", "layers": [
            {"s": 1, "c": 48, "keyLo": 0, "keyHi": 71},
            {"s": 2, "c": 60, "keyLo": 72, "keyHi": 127},
        ]},
    ]
    b = author_samples_bank(127, samples, programs)
    return b


if __name__ == "__main__":
    import sys, glob, os
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        out = sys.argv[2] if len(sys.argv) > 2 else \
            "Hypersonic 2 Content/Samples/127 Demo Kit"
        b = demo_bank()
        data = b.render()
        open(out, "wb").write(data)
        # validate: parse + re-render must round-trip the generated file
        b2 = Bank.parse(data, out)
        assert b2.render() == data, "demo bank round-trip failed"
        print(f"wrote {out}: {len(data)} bytes, {b2.cnt} programs, "
              f"{len(b2.pairs)} samples")
        sys.exit(0)
    root = sys.argv[1] if len(sys.argv) > 1 else \
        "Hypersonic 2 Content"
    files = []
    for pat in ("*", "*/*"):
        files += sorted(glob.glob(os.path.join(root, pat)))
    n = ok = 0
    for fn in files:
        if not os.path.isfile(fn):
            continue
        with open(fn, "rb") as f:
            head = f.read(2)
        if head not in (b"Mi", b"Hy"):
            print(f"skip {fn} ({head!r})")
            continue
        n += 1
        err = roundtrip(fn, verbose=True)
        if err:
            ok += 1
            print(f"FAIL {fn}: {err[0]}: {err[1]}")
    print(f"{n-ok}/{n} byte-exact round-trips")