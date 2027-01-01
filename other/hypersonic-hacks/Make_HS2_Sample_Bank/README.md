# Make HS2 Sample Bank

Converts WAV files or SFZ multisample maps into a Hypersonic 2 Samples bank.

## Files

- `wav_to_milan.py` — command-line converter.
- `milan.py` — Milan bank library used by the converter. Keep it in the same folder.

## Requirements

- Python 3.8 or newer. No extra packages are needed.
- Source audio as PCM WAV: 8-, 16-, 24-, or 32-bit integer; mono or stereo; any sample rate.
  Audio is converted to mono 16-bit PCM at 44.1 kHz for the bank.
- Optional plain-text `.sfz` files for key and velocity mappings.
- A destination in Hypersonic's `Hypersonic 2 Content\Samples\` folder.
  Bank files have **no extension**, and the bank number must be **0–127**.
  The filename prefix should match the `-n` value (default is `127`).

## Inputs

### WAV folder without SFZ

Every WAV becomes one full-range program in the bank.

### Folder containing SFZ files

Every `.sfz` file becomes one program (multisample) inside a single bank.
This is the usual mode when a folder contains several SFZ instruments.

- Referenced WAVs are resolved relative to the SFZ folder or its `default_path`.
- Backslash paths and filenames with missing spaces are handled where possible.
- If a referenced WAV is missing, that region is skipped with a warning; the other
  regions and maps are still converted.
- Supported mapping opcodes: `sample`, `key`, `lokey`, `hikey`, `lovel`, `hivel`,
  `pitch_keycenter`, `pitch_keytrack`, `loop_mode`, `start_loop`, `end_loop`,
  `transpose`, and `tune`.
- Amplitude envelopes, filters, and effects in the SFZ are ignored.
- Non-100% `pitch_keytrack` is expanded into per-note zones and is approximate.
- `tune` is rounded to the nearest MIDI root, so very small cent offsets
  (for example ±10 cents) are not audible as detuning in the bank.

### Single SFZ file

Passing one `.sfz` file directly creates a bank with that one multisample program.

## Usage

Run from this folder (or use the full path to `wav_to_milan.py`).

Convert all SFZ maps in a folder into one bank:

```bat
python wav_to_milan.py "D:\Samples\malicex_sfz" -o "D:\Apps\Audio\Vstplugins\ROMpler\Hypersonic\Hypersonic 2 Content\Samples\127 Demo Bank" -n 127
```

Convert a folder of plain WAV files:

```bat
python wav_to_milan.py "D:\Samples\my_wavs" -o "D:\Apps\Audio\Vstplugins\ROMpler\Hypersonic\Hypersonic 2 Content\Samples\127 My Bank" -n 127
```

Convert one SFZ file:

```bat
python wav_to_milan.py "D:\Samples\my_instrument.sfz" -o "D:\Apps\Audio\Vstplugins\ROMpler\Hypersonic\Hypersonic 2 Content\Samples\127 My Instrument" -n 127
```

Convert only one SFZ map from a folder that contains several:

```bat
python wav_to_milan.py "D:\Samples\my_folder" --sfz "my_instrument.sfz" -o "D:\Apps\Audio\Vstplugins\ROMpler\Hypersonic\Hypersonic 2 Content\Samples\127 My Instrument" -n 127
```

For a single SFZ map only, `--program-name "Name"` overrides the program name
shown inside Hypersonic.

After writing the bank file, restart or rescan Hypersonic's content so the new
bank and its programs appear.
