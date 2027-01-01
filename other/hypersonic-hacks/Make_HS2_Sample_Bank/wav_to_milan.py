#!/usr/bin/env python3
"""Convert PCM WAV files or SFZ instruments into a Hypersonic Samples bank.

Plain folder mode makes one full-range program per WAV.  A folder containing
.sfz files converts every SFZ file it finds into one program per map inside a
single bank; pass --sfz to select only one map instead.  An SFZ file can also
be given directly as the source.  SFZ is parsed as text, not XML.
Global/group/region opcodes and the key mapping opcodes are supported:
sample, key, lokey, hikey, lovel, hivel, pitch_keycenter, pitch_keytrack,
loop_mode, start_loop, end_loop, transpose and tune. Other opcodes are ignored;
amplitude envelopes therefore remain Milan's defaults.

Examples:
    python wav_to_milan.py /path/to/wavs
    python wav_to_milan.py /path/to/sfz_folder -o "127 Demo Bank"
    python wav_to_milan.py /path/to/wavs --sfz instrument.sfz -o "127 My Kit"
    python wav_to_milan.py /path/to/instrument.sfz -o "127 My Kit"

The output defaults to Hypersonic 2 Content/Samples beside this script.  WAVs
are converted to mono signed 16-bit little-endian PCM at 44100 Hz (the rate
assumed by the Milan sample format).  Linear resampling is used when needed.

SFZ pitch_keytrack is not stored as a separate field in a Samples bank.  The
usual 100% setting uses normal multisample zones.  Other values are expanded
into one-note zones with adjusted integer root keys; the containing Hypersonic
patch should use 100% pitch keytracking.  Thus non-100% values are an
approximation, while 0% produces fixed-pitch per-note zones.
"""

import argparse
from array import array
import math
from pathlib import Path
import re
import sys
import wave

from milan import Bank, author_samples_bank

RATE = 44100
_TOKEN = re.compile(r"<\s*[A-Za-z]+\s*>|(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]*\s*=")
_NOTE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d+)$")
_PITCH_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _name(text):
    """Milan strings are printable ASCII and shorter than 80 bytes."""
    text = re.sub(r"[^\x20-\x7e]", "_", str(text)).strip()
    return (text or "Sample")[:79]


def _note(value):
    value = value.strip()
    if re.fullmatch(r"[+-]?\d+", value):
        note = int(value)
    else:
        match = _NOTE.fullmatch(value)
        if not match:
            raise ValueError("invalid MIDI note %r" % value)
        letter, accidental, octave = match.groups()
        pitch = _PITCH_CLASS[letter.upper()]
        if accidental == "#":
            pitch += 1
        elif accidental == "b":
            pitch -= 1
        note = 12 * (int(octave) + 1) + pitch
    if not -1 <= note <= 127:
        raise ValueError("MIDI note outside -1..127: %r" % value)
    return note


def _integer(value, low=0, high=127):
    try:
        result = int(value.strip(), 10)
    except ValueError as exc:
        raise ValueError("invalid integer %r" % value) from exc
    if not low <= result <= high:
        raise ValueError("integer outside %d..%d: %r" % (low, high, value))
    return result


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value.startswith("\"") and not value.endswith("\""):
        return value[1:]                 # tolerate an unmatched opening quote
    return value


def _sfz_tokens(text):
    # SFZ comments run to the end of a line.  Assignment values extend until
    # the next header or opcode, so sample paths may contain spaces.
    text = re.sub(r"//[^\r\n]*", "", text)
    matches = list(_TOKEN.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        yield match.group(0), text[match.end():end].strip()


def read_sfz(path):
    """Return (regions, default_path, global_ops), retaining SFZ scope/order."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    global_ops, control_ops = [], []
    current_group = None
    regions = []
    scope = None
    for token, value in _sfz_tokens(text):
        if token.startswith("<"):
            scope = re.sub(r"[<\s>]", "", token).lower()
            if scope == "global":
                current_group = None
            elif scope == "group":
                current_group = []
            elif scope == "region":
                regions.append({"group": current_group, "ops": []})
            continue
        name = token.split("=", 1)[0]
        item = (name.strip().lower(), _unquote(value))
        if scope == "global":
            global_ops.append(item)
        elif scope == "group" and current_group is not None:
            current_group.append(item)
        elif scope == "region" and regions:
            regions[-1]["ops"].append(item)
        elif scope == "control":
            control_ops.append(item)
    default_path = next((v for k, v in reversed(control_ops) if k == "default_path"), "")
    return regions, default_path, global_ops


def _settings(global_ops, group_ops, region_ops):
    values = {
        "lokey": 0, "hikey": 127, "lovel": 0, "hivel": 127,
        "pitch_keycenter": 60, "pitch_keytrack": 100.0,
        "loop_mode": "one_shot", "start_loop": 0, "end_loop": None,
        "transpose": 0, "tune": 0.0,
    }
    for key, value in list(global_ops) + list(group_ops or []) + region_ops:
        if key == "key":
            note = _note(value)
            values["lokey"] = values["hikey"] = max(note, 0)
            if note < 0:
                values["lokey"], values["hikey"] = -1, -1
            values["pitch_keycenter"] = max(note, 0)
        elif key in values:
            if key in ("pitch_keytrack", "tune"):
                try:
                    values[key] = float(value)
                except ValueError as exc:
                    raise ValueError("invalid %s %r" % (key, value)) from exc
            elif key == "pitch_keycenter":
                try:
                    values[key] = _note(value)
                except ValueError:
                    # SFZ v2's pitch_keycenter=sample needs WAV metadata;
                    # Milan has no such metadata, so use the SFZ default.
                    values[key] = 60
            elif key == "loop_mode":
                values[key] = value.strip().lower()
            elif key in ("start_loop", "end_loop"):
                values[key] = _integer(value, 0, 0xFFFFFFFF)
            elif key == "transpose":
                values[key] = _integer(value, -127, 127)
            elif key in ("lokey", "hikey"):
                values[key] = _note(value)
            else:
                values[key] = _integer(value)
    return values


def _region_layers(sample_index, settings, frames):
    lo, hi = settings["lokey"], settings["hikey"]
    if lo < 0 or hi < 0:
        return []                         # CC-only SFZ region
    if lo > hi:
        raise ValueError("lokey is greater than hikey")
    vel_lo, vel_hi = settings["lovel"], settings["hivel"]
    if vel_lo > vel_hi:
        raise ValueError("lovel is greater than hivel")
    center = settings["pitch_keycenter"]
    if not 0 <= center <= 127:
        raise ValueError("pitch_keycenter outside 0..127")

    loop_mode = settings["loop_mode"]
    if loop_mode == "one_shot":
        loop = None
    elif loop_mode.startswith("loop_"):
        start = settings["start_loop"]
        end = settings["end_loop"]
        if end is None:
            end = max(1, frames - 2)       # leave a safe final-frame margin
        if not 0 <= start < end < frames:
            raise ValueError("invalid SFZ loop points")
        loop = (start, end)
    else:
        raise ValueError("unsupported loop_mode %r" % loop_mode)

    keytrack = settings["pitch_keytrack"]
    normal = math.isclose(keytrack, 100.0, abs_tol=1e-9)
    pitch_offset = settings["transpose"] + settings["tune"] / 100.0
    notes = [None] if normal else list(range(lo, hi + 1))
    layers = []
    for note in notes:
        key_lo, key_hi = (lo, hi) if normal else (note, note)
        root = max(0, min(127, int(round(center - pitch_offset))))
        if not normal:
            # With normal Hypersonic keytracking, rate is proportional to
            # 2**((played_note-root)/12). Choose the root that gives SFZ's
            # requested response, rounded to a MIDI key.
            exact = note - ((note - center) * keytrack / 100.0 + pitch_offset)
            root = max(0, min(127, int(round(exact))))
        layer = {
            "s": sample_index, "velLo": vel_lo, "velHi": vel_hi,
            "keyLo": key_lo, "keyHi": key_hi, "c": root,
        }
        if loop is not None:
            layer["loop"] = loop
        layers.append(layer)
    return layers


def _decode_pcm(raw, width, channels):
    if width == 2:
        values = array("h")
        values.frombytes(raw)
        if sys.byteorder != "little":
            values.byteswap()
    elif width == 1:
        values = array("h", ((byte - 128) << 8 for byte in raw))
    elif width == 3:
        values = array("h")
        for i in range(0, len(raw), 3):
            value = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
            if value & 0x800000:
                value -= 1 << 24
            values.append(value >> 8)
    elif width == 4:
        words = array("i")
        words.frombytes(raw)
        if sys.byteorder != "little":
            words.byteswap()
        values = array("h", (word >> 16 for word in words))
    else:
        raise ValueError("unsupported PCM sample width %d" % width)
    if channels != 1:
        mono = array("h")
        for i in range(0, len(values), channels):
            mono.append(int(sum(values[i:i + channels]) / channels))
        values = mono
    return values


def _resample(values, source_rate):
    output_length = max(1, int(round(len(values) * RATE / source_rate)))
    result = array("h")
    scale = source_rate / RATE
    last = len(values) - 1
    for i in range(output_length):
        position = i * scale
        left = int(position)
        if left >= last:
            result.append(values[-1])
            continue
        fraction = position - left
        value = values[left] * (1.0 - fraction) + values[left + 1] * fraction
        result.append(max(-32768, min(32767, int(round(value)))))
    return result


def read_wav(path):
    """Read a PCM WAV and return Milan's mono int16/44.1 kHz byte representation."""
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            width = source.getsampwidth()
            rate = source.getframerate()
            raw = source.readframes(source.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("%s: %s" % (path, exc)) from exc
    if not raw:
        raise ValueError("%s: empty WAV" % path)
    if width == 2 and channels == 1 and rate == RATE:
        return raw
    values = _decode_pcm(raw, width, channels)
    if rate != RATE:
        values = _resample(values, rate)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def _wav_files(folder):
    return sorted((p for p in Path(folder).rglob("*")
                   if p.is_file() and p.suffix.lower() == ".wav"),
                  key=lambda p: str(p).lower())


def _sfz_files(folder):
    return sorted((p for p in Path(folder).rglob("*")
                   if p.is_file() and p.suffix.lower() == ".sfz"),
                  key=lambda p: str(p).lower())


def _default_output(source, number):
    folder = source if source.is_dir() else source.parent
    return (Path(__file__).resolve().parent / "Hypersonic 2 Content" / "Samples"
            / ("%03d %s" % (number, _name(folder.name))))


def convert(source, output=None, number=127, sfz_path=None, program_name=None):
    source = Path(source)
    if not 0 <= number <= 127:
        raise ValueError("bank number must be in 0..127")
    sfz_files = []
    if source.is_dir():
        folder = source
        candidates = _wav_files(folder)
        discovered = _sfz_files(folder)
        if sfz_path is not None:
            sfz_files = [sfz_path]
        elif discovered:
            sfz_files = discovered
        elif not candidates:
            raise ValueError("no WAV or SFZ files in %s" % folder)
    elif source.suffix.lower() == ".sfz":
        folder = source.parent
        sfz_files = [source]
    else:
        raise ValueError("source must be a folder or .sfz file")
    if sfz_path is not None:
        sfz_path = Path(sfz_path)
        if not sfz_path.is_absolute() and not sfz_path.exists():
            candidate = folder / sfz_path
            if candidate.exists():
                sfz_path = candidate
        if not sfz_path.is_file():
            raise ValueError("SFZ file not found: %s" % sfz_path)
        if source.is_dir():
            sfz_files = [sfz_path]
    if len(sfz_files) > 1 and program_name:
        raise ValueError("--program-name requires a single SFZ file")

    samples, sample_indices, programs = [], {}, []
    sample_frames = []
    warnings = []

    def sample_index(path):
        path = Path(path).resolve()
        if not path.exists():
            # Some SFZ files omit spaces present in the actual WAV names.
            wanted = re.sub(r"\s+", "", path.name).casefold()
            matches = sorted(
                (p for p in path.parent.rglob("*")
                 if p.is_file() and p.suffix.lower() == ".wav"
                 and re.sub(r"\s+", "", p.name).casefold() == wanted),
                key=lambda p: str(p).lower())
            if len(matches) == 1:
                path = matches[0].resolve()
        if path not in sample_indices:
            pcm = read_wav(path)
            index = len(samples) + 1
            samples.append(pcm)
            sample_frames.append(len(pcm) // 2)
            sample_indices[path] = index
        return sample_indices[path]

    def add_sfz(sfz):
        regions, default_path, global_ops = read_sfz(sfz)
        base = sfz.parent
        if default_path:
            default = Path(default_path.replace("\\", "/"))
            base = default if default.is_absolute() else base / default
        layers = []
        for region_number, region in enumerate(regions, 1):
            try:
                settings = _settings(global_ops, region["group"], region["ops"])
                sample_value = next((v for k, v in reversed(region["ops"])
                                     if k == "sample"), None)
                if sample_value is None:
                    sample_value = next((v for k, v in reversed(region["group"] or [])
                                         if k == "sample"), None)
                if sample_value is None:
                    sample_value = next((v for k, v in reversed(global_ops)
                                         if k == "sample"), None)
                if sample_value is None:
                    warnings.append("%s region %d: region without sample skipped"
                                    % (sfz, region_number))
                    continue
                sample_path = Path(sample_value.replace("\\", "/"))
                if not sample_path.is_absolute():
                    sample_path = base / sample_path
                index = sample_index(sample_path)
                layers.extend(_region_layers(index, settings, sample_frames[index - 1]))
            except (ValueError, OSError) as exc:
                warnings.append("%s region %d: %s" % (sfz, region_number, exc))
        if not layers:
            raise ValueError("no usable SFZ regions in %s" % sfz)
        name = program_name if len(sfz_files) == 1 else None
        programs.append({"name": _name(name or sfz.stem), "layers": layers})

    if sfz_files:
        for sfz in sfz_files:
            add_sfz(sfz)
    else:
        for path in candidates:
            programs.append({"name": _name(path.stem),
                             "layers": [{"s": sample_index(path)}]})

    bank = author_samples_bank(number, samples, programs)
    data = bank.render()
    # Check the actual bytes that will be dropped into the content folder.
    assert Bank.parse(data, str(output or source)).render() == data
    output = Path(output) if output is not None else _default_output(source, number)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    for warning in warnings:
        print("warning: " + warning, file=sys.stderr)
    return output, len(samples), len(programs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="WAV folder or SFZ file")
    parser.add_argument("-o", "--output", type=Path, help="output Milan bank path")
    parser.add_argument("-n", "--number", type=int, default=127, help="bank number (default: 127)")
    parser.add_argument("--sfz", type=Path, help="SFZ file to use instead of folder discovery")
    parser.add_argument("--program-name", help="name inside the bank (default: SFZ filename)")
    args = parser.parse_args(argv)
    try:
        output, sample_count, program_count = convert(
            args.source, output=args.output, number=args.number,
            sfz_path=args.sfz, program_name=args.program_name)
    except (OSError, ValueError) as exc:
        parser.exit(1, "error: %s\n" % exc)
    print("wrote %s (%d samples, %d programs)" % (output, sample_count, program_count))


if __name__ == "__main__":
    main()
