# Colour to Sound — Python edition

Hue picks the note, brightness sets its volume. One file, nothing to compile.

## Start here

1. Download **Colour to Sound (Python).zip** and unzip it. You get a folder with
   `colour_to_sound.py`, `Start (Windows).bat` and a readme.
2. Double-click **Start (Windows).bat**. The first run builds a private `.venv` in that
   folder and installs numpy, scipy, opencv-python and sounddevice. Later runs start
   immediately.
3. Allow the camera when Windows asks.

Why the zip: the launcher only starts the program, it is not the program. Downloading the
`.bat` on its own into `Downloads` makes it look for `live.py` in `Downloads`, which is
not there. The zip keeps the launcher, the program and the readme in one folder.

## Everything in one file

`colour_to_sound.py` contains the whole thing — colour mapping, oscillator bank, offline
renderer and live loop — so it runs from any folder with no companion files:

```bash
python colour_to_sound.py live --preview
python colour_to_sound.py live --preview --scale pentatonic-minor --octaves 2
python colour_to_sound.py live --list-devices
python colour_to_sound.py render --demo --out demo.wav
```

The `render` command needs no camera: it writes the built-in test pattern to a wav, so
you can hear the mapping before pointing a lens at anything. That is the fast way to
judge a change.

## How the mapping works

Each frame is cut into a grid of cells (6 rows × 8 columns by default) and each cell is
averaged in **linear light**, so dark areas are not overweighted. Then:

- **hue** → which note: `floor(hue / 360 × voices)` over the scale's degrees
- **brightness** → volume: `amplitude = brightness ** gamma`, silent below `gate`
- **horizontal position** → stereo pan, equal-power law

Cells that land on the same note are **averaged, not summed** — a wall of one colour is
one note at its own brightness, not a 24-voice pile-up. A nearly grey cell has no
meaningful hue and fades out of the vote entirely.

No note is ever retriggered. Each voice is a permanent oscillator with a one-pole gain
smoother: 30 ms up, 250 ms down. At 30 fps a naive design fires 30 note-ons per second
and sounds like a Geiger counter; this crossfades instead. The mix goes through `tanh`,
so a white wall cannot clip.

## The parameters that matter

| flag | meaning |
| --- | --- |
| `--scale` | pentatonic-major, pentatonic-minor, major, minor, chromatic |
| `--root` | MIDI note of the lowest voice; 48 = C3 |
| `--octaves` | how many octaves of the scale exist as voices |
| `--brightness value\|luma` | brightest channel (recommended) or true luminance |
| `--exposure` | pixel brightness that counts as full volume |
| `--gamma` | brightness → amplitude curve, 1.7 by default |
| `--gate` | below this brightness, silence |
| `--block` | audio buffer in samples; 1024 if it crackles, 256 if it lags |

`--brightness luma` is the physically honest choice and sounds wrong: at equal value a
saturated blue is about a third as luminous as a red, so blues nearly vanish. `value`
treats colours as equally loud, which is what people expect from a colour instrument.

## Scriabin tuning: the majority colour is the key

Notes now follow the circle of fifths, using the colours Scriabin heard for each key:

    C red | G orange-pink | D yellow | A green | E pearly blue-white | B pale blue
    F# bright blue | Db violet | Ab purple-violet | Eb steel | Bb dark steel | F dark red

How it works:
1. Every cell of the grid is matched to the nearest of those twelve colours.
2. The colour that most cells have becomes the KEY, the tonic of the scale. It is shown
   in the top-left of the preview with a colour swatch.
3. Every cell plays the note of its own colour, pulled into that key's scale. Cells of
   the majority colour play the tonic. A colour that is not in the key moves to the
   nearest note that is.
4. The key only changes after a new colour has been in front for 1 second (**Key hold**),
   so a hand passing through the picture does not modulate the music. The voices glide
   to the new pitches rather than jumping.
5. Cells higher in the picture play higher octaves. `--no-row-octaves` turns that off.

Flags: `--scale major` (default; also minor, pentatonic-major, pentatonic-minor,
chromatic), `--key-hold 1.0`, `--tuning hue` for the old fixed hue-to-pitch mapping.
The **Tuning** slider flips between the two while it plays, and **Key hold** is a slider
too. It works in both modes: in change mode, a colour change plays the note that colour
has in the current key.

The twelve colours are a table called SCRIABIN_KEYS near the top of colour_to_sound.py.
Edit the hue / saturation / value of any row to match the chart you prefer.

## Three note modes: hold, trigger, trigger with decay

The **Mode** slider has three positions, and `--mode` takes the same three:

| Mode | slider | `--mode` | what a note does |
| --- | --- | --- | --- |
| **Hold** | 0 | `continuous` | a colour that stays in view keeps sounding. This is the drone |
| **Trigger** | 1 | `change` | silence until a cell changes colour, then that cell's new colour plays and fades |
| **Trigger + decay** | 2 | `majority` | hold for most notes, but the notes **most of the picture is playing** are plucked instead |

The third one is the cure for too much drone. Press **M** to cycle the three, or drag the
slider, while it plays.

### Trigger + decay: only the majority notes decay

A wall of one colour is one voice held at a fixed level, and in hold mode it never stops.
In this mode, a note that is playing at least **Majority %** of the sounding cells (a
quarter by default) is *plucked*: it fires when it starts sounding, or when its level moves
by more than **Change %**, then holds for 80 ms and decays over **Note length** — but it
does not fall to silence. It decays to a **Bed**, a quiet sustain (18% of its own level by
default), so a still picture keeps a soft cushion of sound under everything instead of
going dead. Notes played by a minority of cells keep holding at full level, so one bright
spot in a dark room still sings instead of clicking.

| slider / flag | meaning |
| --- | --- |
| **Majority %** / `--majority 0.25` | how much of the picture a note must cover to count as a majority note. Lower = more notes decay = less drone; 0 = every note plucks; 100 = only a full-frame colour does. Above 1 the number is read as a cell count (`--majority 20`) |
| **Change %** / `--change 0.12` | how far a majority note's level must move before it plucks again |
| **Note length** / `--note-length 0.5` | how long the pluck takes to fade |
| **Bed %** / `--bed 0.18` | what the pluck leaves behind: the quiet level the majority note sustains at, as a share of its own volume. 0 = the old behaviour, where a still picture went completely silent; 40-50 = the drone coming back |

Measured on a wall of one colour, a pluck starts at 0.30 and settles at 0.065 with the
default bed, against 0.31 for hold mode: about a seventh the volume of the drone, which
reads as a soft bed rather than a drone. `--bed 0` gives 0.000, which is silence.

    python colour_to_sound.py live --preview --mode majority
    python colour_to_sound.py live --preview --mode majority --majority 0.1   # more decay
    python colour_to_sound.py live --preview --mode majority --bed 0.3        # louder bed
    python colour_to_sound.py live --preview --mode majority --bed 0          # no bed at all

`Note Modes Compared.wav` in the main folder plays four short sections, so you can hear the
difference before touching a camera:

1. **hold**, one colour filling the frame: a steady drone that never stops
2. **trigger + decay**, the same picture: the pluck falls to the bed, a soft sustained
   cushion, and never returns to the drone
3. **trigger + decay**, colour with two small accents: the majority colour falls back to the
   bed while the accents keep sounding at full level
4. **trigger**, a scene that keeps changing: plucks with no bed and no drone

### Trigger mode

Silence until something changes, then the cell that changed plays its new colour as a note
that rings out and fades. The cells that just fired flash yellow in the preview.

    python colour_to_sound.py live --preview --mode change

How it decides: each cell remembers the colour it last fired on. When it drifts further
than **Change %** from that, it fires and remembers the new colour. Camera noise stays
under the threshold so a still scene is silent, and a slow fade fires once it has moved
far enough. A cell that changes to black or grey makes no note (there is no colour to
play); a cell that is already dim plays quietly, as usual.

| slider / flag | meaning |
| --- | --- |
| **Change %** / `--change 0.12` | how far a colour must move to fire. Lower = touchier. Raise it if the camera noise sets it off |
| **Note length** / `--note-length 0.5` | how long a note takes to fade, in seconds |
| `--retrigger 0.08` | minimum seconds between two notes from the same cell |

The offline renderer takes the same flags, so you can hear it without a camera:
`python colour_to_sound.py render --demo --mode change --out demo.wav`

## Sliders (live preview)

The preview window now has slider bars along the bottom. Drag them while it plays:

| slider | what it does |
| --- | --- |
| **Tuning / Key hold** | see "Scriabin tuning" above |
| **Mode** | 0 = hold, 1 = trigger, 2 = trigger with decay for the majority notes. The **M** key cycles them |
| **Change % / Note length** | see "Three note modes" above |
| **Majority %** | trigger + decay only: how much of the picture a note must cover before it decays instead of holding |
| **Bed %** | trigger + decay only: the quiet level a plucked note sustains at. 0 = silence |
| **Mirror** | 1 = like a selfie. The **F** key toggles it |
| **Brightness %** | multiplies the picture itself, 0-400%. Works on every camera; the preview shows exactly what the sound is hearing. **Start here.** |
| **Cam brightness** | your webcam's own brightness setting (hardware). Not every camera honours it |
| **Cam exposure** | the camera's shutter. Only works while auto-exposure is locked off (the default) |
| **Sensitivity %** | how bright a pixel must be to reach full volume; higher = dim scenes play louder |
| **Gamma %** | brightness to volume curve; lower = dark colours louder |
| **Gate %** | silence below this brightness; raise it to stop a faint hum |
| **Volume** | overall output level |

The current values are printed in the bottom-left of the preview. If Cam brightness moves
the wrong way or does nothing, your camera uses a different range: pass
`--cam-brightness-range -64,64`. Start values can be set with `--gain`, `--exposure`,
`--gamma`, `--gate` and `--master`. `--no-sliders` hides the bars.

Press **F** to mirror the picture, **M** to cycle the note modes, **Esc** to quit.

## Mirroring the picture

    python colour_to_sound.py live --preview --flip        # like a selfie
    python colour_to_sound.py live --preview --flip-v      # upside down, inverted camera

**Start (Windows).bat** already passes `--flip`, so the picture is mirrored when you start
from the launcher; drag the **Mirror** slider to 0, or remove the flag, to see it the other
way round.

The mirror happens *before* the colour analysis, so the sound follows what you see: the
notes on the left of the mirrored picture still come out of the left speaker.

## Turning up the brightness

Four knobs, doing four different things. Check which problem you have before turning one:

| symptom | knob | direction |
| --- | --- | --- |
| everything is too quiet | `--master` | up to 1.0 (it saturates gently past ~0.9) |
| dim scenes are silent, bright ones are fine | `--exposure` | **down**, from 0.35 to 0.2 |
| dark colours play but faintly | `--gamma` | down, from 1.7 to 1.2 |
| the camera picture itself is dark | `--cam-gain`, `--cam-exposure` | up, or `--no-lock` to let it auto-expose |
| near-black hum that won't stop | `--gate` | up, to 0.06 |

`--exposure` is the inverse of the app's Sensitivity slider: it is the pixel brightness
that counts as *full* volume, so a smaller number makes the instrument more sensitive.
The app multiplies, this divides; same knob, opposite direction, because one reads as a
threshold and the other as a gain.

`--master` alone will not rescue a dim scene: the voices are already quiet because the
input is quiet, and turning master up raises the hum with the notes.

    python colour_to_sound.py live --preview --exposure 0.2 --gamma 1.4 --master 0.95

## The gotcha

Auto white balance rewrites your hue map as you pan, so the notes drift for no reason.
The program turns it off at the driver, along with auto exposure. `--no-lock` puts it back
if you want to see the difference. This is the one problem the browser version cannot fix
properly, which is why the Python edition still exists.

## The browser version

`/rool-drive/Applications/colour-to-sound` is the same instrument as a web app, with no
Python at all. Use it if Python keeps getting in the way.
