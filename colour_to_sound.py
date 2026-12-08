"""
Colour -> sound, in one file.

    python colour_to_sound.py render --demo --out demo.wav
    python colour_to_sound.py live --preview
    python colour_to_sound.py live --list-devices

Everything is here on purpose: three files that must sit beside each other is
how you end up with "can't open file live.py". Copy this one file anywhere.

Requires:  pip install numpy scipy opencv-python sounddevice
"""

import argparse
import colorsys
import sys
import threading
import time

import numpy as np


# ============================================================== the mapping =

SCALES = {
    "pentatonic-major": [0, 2, 4, 7, 9],       # C D E G A   - forgiving, never clashes
    "pentatonic-minor": [0, 3, 5, 7, 10],      # C Eb F G Bb - darker
    "major":            [0, 2, 4, 5, 7, 9, 11],
    "minor":            [0, 2, 3, 5, 7, 8, 10],
    "chromatic":        list(range(12)),
}
SCALE_NAMES = ["pentatonic-major", "pentatonic-minor", "major", "minor", "chromatic"]
SCALE_LABELS = {
    "pentatonic-major": "Pentatonic Major (5-note bright)",
    "pentatonic-minor": "Pentatonic Minor (5-note dark)",
    "major":            "Major (7-note bright)",
    "minor":            "Minor (7-note expressive)",
    "chromatic":        "Chromatic (all 12 notes)",
}

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(midi):
    return f"{NOTE_NAMES[int(midi) % 12]}{int(midi) // 12 - 1}"


def scale_notes(root=48, octaves=3, scale="pentatonic-major"):
    """MIDI numbers for `octaves` octaves of `scale`, starting at `root`.
    Default: C3 up to A5 on a major pentatonic = 15 notes."""
    steps = SCALES[scale]
    return [root + 12 * o + s for o in range(octaves) for s in steps]


def hz(midi):
    return 440.0 * 2.0 ** ((np.asarray(midi, dtype=float) - 69.0) / 12.0)


# ---------------------------------------------------- Scriabin's colour keys --
#
# Scriabin heard keys as colours. These are the twelve keys in CIRCLE-OF-FIFTHS
# order, each with the colour usually credited to him, written as a target
# (hue in degrees, saturation 0..1, value 0..1). Edit this table to taste: a cell
# is given to whichever row is nearest to its colour.
#
#            key   pitch-class  name                (hue, sat, value)
SCRIABIN_KEYS = [
    ("C",  0,  "red",               (  0, 1.00, 1.00)),
    ("G",  7,  "orange-pink",       ( 20, 0.60, 1.00)),
    ("D",  2,  "yellow",            ( 55, 0.90, 1.00)),
    ("A",  9,  "green",             (120, 0.80, 0.80)),
    ("E",  4,  "pearly blue-white", (200, 0.30, 1.00)),
    ("B", 11,  "pale blue",         (215, 0.55, 0.90)),
    ("F#", 6,  "bright blue",       (230, 0.90, 1.00)),
    ("Db", 1,  "violet",            (270, 0.75, 0.85)),
    ("Ab", 8,  "purple-violet",     (290, 0.55, 0.70)),
    ("Eb", 3,  "steel",             (215, 0.18, 0.75)),
    ("Bb", 10, "dark steel",        (225, 0.30, 0.50)),
    ("F",  5,  "dark red",          (  0, 1.00, 0.55)),
]
KEY_PC = np.array([k[1] for k in SCRIABIN_KEYS])
KEY_HSV = np.array([k[3] for k in SCRIABIN_KEYS], dtype=float)
KEY_BGR = [tuple(int(255 * c) for c in colorsys.hsv_to_rgb(h / 360.0, sat, v))[::-1]
           for (_, _, _, (h, sat, v)) in SCRIABIN_KEYS]


class Tuner:
    """
    Decides which voice each cell plays, and what pitch each voice has.

    tuning="hue":      the old way. Hue is spread over a fixed scale.
    tuning="scriabin": every cell's colour is matched to the nearest of Scriabin's
        twelve key colours. The colour that most cells have becomes the KEY (the
        tonic of the scale). Every cell then plays the note of its own colour,
        pulled into that key's scale. A cell of the majority colour plays the
        tonic. The key only changes after a new colour has stayed in front for
        `key_hold` seconds, so a passing hand does not modulate the music.
    Voices run up through `octaves` octaves of the scale. With row_octaves on,
    cells higher in the picture play higher octaves.
    """

    def __init__(self, gy, gx, root=48, octaves=3, scale="major", row_octaves=True):
        self.key = 0                       # index into SCRIABIN_KEYS (starts on C)
        self._cand, self._since = None, 0.0
        self._seen = False                 # has any colour been seen yet?
        self._sig = None
        self.configure(gy, gx, root, octaves, scale, row_octaves)

    def configure(self, gy, gx, root, octaves, scale, row_octaves=True):
        self.row_octaves = bool(row_octaves)
        sig = (int(gy), int(gx), int(root), int(octaves), str(scale))
        if sig != self._sig:
            self._sig = sig
            self.gy, self.gx, self.root, self.octaves, self.scale = sig
            self.steps = np.array(SCALES[self.scale])
            self.m = len(self.steps)
            self.n = self.m * self.octaves
            self.notes = np.array(scale_notes(self.root, self.octaves, self.scale))
            rows = (np.arange(self.gy) + 0.5) / self.gy
            self._row_oct_on = np.minimum(((1.0 - rows) * self.octaves).astype(int),
                                          self.octaves - 1)
            self._row_oct_off = np.zeros(self.gy, dtype=int)
            # for each semitone above the tonic: which scale degree is nearest?
            cand = np.concatenate([self.steps, self.steps + 12])
            self.degree = np.array([int(np.argmin(np.abs(cand - r))) for r in range(12)])
        self.row_oct = self._row_oct_on if self.row_octaves else self._row_oct_off

    # -- colour -> Scriabin key index (-1 = no colour) --
    @staticmethod
    def classify(cells):
        hue, sat = cells["hue"], cells["sat"]
        val = cells["rgb"].max(axis=-1)
        out = np.full(hue.shape, -1, dtype=int)
        ok = np.isfinite(hue)
        if not ok.any():
            return out
        h, s_, v = hue[ok][:, None], sat[ok][:, None], val[ok][:, None]
        dh = np.abs(h - KEY_HSV[None, :, 0])
        dh = np.minimum(dh, 360.0 - dh) / 180.0
        w_h = np.clip(s_ / 0.35, 0.15, 1.0)      # a washed-out colour has an unreliable hue
        dist = w_h * dh + 0.8 * np.abs(s_ - KEY_HSV[None, :, 1]) \
            + 0.5 * np.abs(v - KEY_HSV[None, :, 2])
        out[ok] = np.argmin(dist, axis=1)
        return out

    def update(self, cells, amp, now, tuning="scriabin", key_hold=1.0, row_octaves=None):
        """-> idx[gy,gx]: voice number per cell, -1 = silent. Also refreshes self.notes."""
        if row_octaves is not None:
            self.row_octaves = bool(row_octaves)
        self.row_oct = self._row_oct_on if self.row_octaves else self._row_oct_off

        if tuning != "scriabin":
            self.notes = np.array(scale_notes(self.root, self.octaves, self.scale))
            hue = cells["hue"]
            idx = np.full(hue.shape, -1, dtype=int)
            ok = np.isfinite(hue)
            idx[ok] = np.clip((hue[ok] / 360.0 * self.n).astype(int), 0, self.n - 1)
            return idx

        kidx = self.classify(cells)
        voting = (kidx >= 0) & (amp > 0)
        if voting.any():
            counts = np.bincount(kidx[voting], minlength=len(SCRIABIN_KEYS))
            top = int(np.argmax(counts))
            if not self._seen:
                self.key, self._seen = top, True                 # first look: no waiting
            if top == self.key:
                self._cand = None
            elif top != self._cand:
                self._cand, self._since = top, now
            elif now - self._since >= key_hold:
                self.key, self._cand = top, None

        tonic = int(KEY_PC[self.key])
        base = 12 * (self.root // 12) + tonic
        self.notes = np.array([base + 12 * o + st for o in range(self.octaves)
                               for st in self.steps])

        rel = (KEY_PC[np.maximum(kidx, 0)] - tonic) % 12
        deg = self.degree[rel]
        oct_ = self.row_oct[:, None] + (deg >= self.m)
        deg = np.where(deg >= self.m, 0, deg)
        over = oct_ >= self.octaves                    # no room above: stay in the top octave
        oct_ = np.where(over, self.octaves - 1, oct_)
        idx = deg + self.m * oct_
        return np.where(kidx >= 0, np.clip(idx, 0, self.n - 1), -1)

    def key_text(self, tuning="scriabin"):
        if tuning != "scriabin":
            return None
        name, _, colour, _ = SCRIABIN_KEYS[self.key]
        return "KEY: %s  (%s)   scale: %s" % (name, colour, self.scale)


# ------------------------------------------------------------- colour -------

def srgb_to_linear(c):
    c = np.asarray(c, dtype=float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, dtype=float), 0.0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


def _block_mean(a, gy, gx):
    """Average an (H, W, 3) array down to (gy, gx, 3) with unequal edges."""
    h, w = a.shape[:2]
    ys = np.linspace(0, h, gy + 1).astype(int)
    xs = np.linspace(0, w, gx + 1).astype(int)
    out = np.empty((gy, gx, a.shape[2]), dtype=float)
    for j in range(gy):
        for i in range(gx):
            out[j, i] = a[ys[j]:ys[j + 1], xs[i]:xs[i + 1]].mean(axis=(0, 1))
    return out


def _rgb_to_hue_sat(rgb_srgb):
    """rgb in 0..1 sRGB -> hue 0..360, sat 0..1. Vectorised over an (N,3) array."""
    rgb = np.asarray(rgb_srgb, dtype=float)
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    mx = rgb.max(axis=1)
    mn = rgb.min(axis=1)
    d = mx - mn
    safe_d = np.maximum(d, 1e-12)
    with np.errstate(invalid="ignore", divide="ignore"):
        h = np.where(mx == r, ((g - b) / safe_d) % 6.0,
            np.where(mx == g, (b - r) / safe_d + 2.0,
                              (r - g) / safe_d + 4.0)) * 60.0
    hue = np.where(d <= 1e-9, 0.0, h % 360.0)
    sat = np.where(mx > 1e-9, d / np.maximum(mx, 1e-12), 0.0)
    return hue, np.clip(sat, 0.0, 1.0)


def analyse(frame_rgb, gy=6, gx=8, exposure=0.35, brightness="value"):
    """
    One video frame (H, W, 3) uint8 sRGB -> per-cell arrays.

    Brightness is measured on the *linear* light (averaging gamma-encoded
    pixels makes dark areas wrong). The colour of a cell is judged from the
    average light re-encoded to sRGB, so a patch of mixed colours desaturates
    the way the eye expects.

    Returns dict with hue[gy,gx] (0..360), luma[gy,gx] (0..~1), pan[gy,gx] (-1..1).
    """
    small = _block_mean(frame_rgb.astype(float) / 255.0, gy, gx)   # sRGB means
    lin = srgb_to_linear(small)
    if brightness == "luma":
        # true relative luminance, as a camera or a light meter would report it
        bright = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    else:
        # HSV "value": the brightest channel. A saturated blue then sounds as
        # loud as a saturated red, which is what people expect from a colour.
        bright = lin.max(axis=-1)

    flat = linear_to_srgb(lin.reshape(-1, 3))
    hue, sat = _rgb_to_hue_sat(flat)
    hue = hue.reshape(gy, gx)
    sat = sat.reshape(gy, gx)
    # a nearly-grey cell has no meaningful hue; fade its vote out on saturation
    hue = np.where(sat > 0.05, hue, np.nan)

    pan = np.linspace(-1.0, 1.0, gx)[None, :].repeat(gy, axis=0)
    return {"hue": hue, "luma": bright, "sat": sat, "pan": pan, "rgb": small}


def _amplitudes(luma, exposure, gate, gamma):
    """brightness -> amplitude, shared by all modes"""
    v = np.clip(luma / max(exposure, 1e-6), 0.0, 1.0)
    return np.where(v < gate, 0.0,
                    np.clip((v - gate) / max(1.0 - gate, 1e-6), 0.0, None) ** gamma)


def cells_to_targets(cells, n_voices, exposure=0.35, gate=0.03, gamma=1.7, idx=None):
    """
    Cells -> amplitude targets per voice, left and right (equal-power pan).

    Brightness -> amplitude uses a power curve on purpose: loudness grows as
    amplitude**0.6 (Stevens' law), so amplitude = brightness**1.7 is what makes
    *perceived* loudness track the pixel values.

    Cells voting for the same note are AVERAGED, not summed, so a big flat wall
    of one colour is one note at that brightness rather than a 24-voice pile-up.
    """
    hue = cells["hue"].ravel()
    luma = cells["luma"].ravel()
    pan = cells["pan"].ravel()

    amp = _amplitudes(luma, exposure, gate, gamma)

    if idx is None:                                # default: spread hue over the voices
        keep = np.isfinite(hue) & (amp > 0)
        idx = np.clip((hue[keep] / 360.0 * n_voices).astype(int), 0, n_voices - 1)
    else:                                          # the Tuner already chose a voice per cell
        idx = np.asarray(idx).ravel()
        keep = (idx >= 0) & (amp > 0)
        idx = idx[keep]

    p = (pan[keep] + 1.0) * 0.25 * np.pi           # equal-power pan law
    gl = np.cos(p) * amp[keep]
    gr = np.sin(p) * amp[keep]

    count = np.bincount(idx, minlength=n_voices).astype(float)
    share = np.where(count[idx] > 0, 1.0 / np.maximum(count[idx], 1), 0.0)

    L = np.zeros(n_voices)
    R = np.zeros(n_voices)
    np.add.at(L, idx, gl * share)
    np.add.at(R, idx, gr * share)

    # a chord of 15 notes should not be 15x louder than one note
    busy = int(((L + R) > 0.02).sum())
    quiet = 1.0 / np.sqrt(max(1, busy))
    return L * quiet, R * quiet


# ======================================================= change -> note trigger =

class Trigger:
    """
    "Change" mode: silence until a cell changes colour, then play that cell's new
    colour as a note that rings out and fades.

    Each cell remembers a reference colour. When the cell drifts further than
    `thresh` from it, the cell fires and the reference moves to the new colour.
    Comparing against the last *fired* colour, not the previous frame, means
    camera noise never fires (it stays under the threshold) and a slow fade still
    fires once it has travelled far enough. A cell that changes to black or grey
    just resets quietly: there is no note for it to play.
    """

    HOLD = 0.08     # seconds a fresh note stays at full level before it decays

    def __init__(self, gy, gx, n_voices):
        self.gy, self.gx, self.n = int(gy), int(gx), int(n_voices)
        self.reset()

    def reset(self):
        self.ref = None
        self.last = np.full((self.gy, self.gx), -1e9)     # when each cell last fired
        self.L = np.zeros(self.n)
        self.R = np.zeros(self.n)
        self.hold = np.zeros(self.n)
        self.t = None

    def update(self, cells, now, thresh=0.12, note_len=0.5, gap=0.08,
               exposure=0.35, gate=0.03, gamma=1.7, idx=None, voice_mask=None):
        dt = 0.0 if self.t is None else max(0.0, now - self.t)
        self.t = now

        # let the ringing notes die away (after their short hold)
        decay = np.exp(-dt / max(note_len, 1e-3))
        ringing = now >= self.hold
        self.L = np.where(ringing, self.L * decay, self.L)
        self.R = np.where(ringing, self.R * decay, self.R)

        rgb = cells["rgb"]
        if self.ref is None or self.ref.shape != rgb.shape:  # first frame or grid resize
            self.ref = rgb.copy()
            return self.L.copy(), self.R.copy()

        dist = np.sqrt(((rgb - self.ref) ** 2).sum(axis=-1)) / np.sqrt(3.0)   # 0..1
        fire = (dist > thresh) & ((now - self.last) >= gap)
        self.ref = np.where(fire[..., None], rgb, self.ref)
        self.last = np.where(fire, now, self.last)

        hue = cells["hue"]
        amp = _amplitudes(cells["luma"], exposure, gate, gamma)
        if idx is None:
            play = fire & np.isfinite(hue) & (amp > 0)
            vidx = np.clip((np.nan_to_num(hue) / 360.0 * self.n).astype(int), 0, self.n - 1)
        else:
            vidx = np.asarray(idx)
            play = fire & (vidx >= 0) & (amp > 0)
        if voice_mask is not None:
            play &= np.asarray(voice_mask, dtype=bool)[np.clip(vidx, 0, self.n - 1)]
        if play.any():
            idx = vidx[play]
            p = (cells["pan"][play] + 1.0) * 0.25 * np.pi
            # cells firing the same note are averaged, as in continuous mode, so a
            # whole-screen change is one note, not a pile-up
            count = np.maximum(np.bincount(idx, minlength=self.n), 1)
            nl = np.bincount(idx, weights=np.cos(p) * amp[play], minlength=self.n) / count
            nr = np.bincount(idx, weights=np.sin(p) * amp[play], minlength=self.n) / count
            self.L = np.maximum(self.L, nl)
            self.R = np.maximum(self.R, nr)
            self.hold[idx] = now + self.HOLD

        busy = int(((self.L + self.R) > 0.02).sum())
        quiet = 1.0 / np.sqrt(max(1, busy))
        return self.L * quiet, self.R * quiet


# ============================================ majority -> plucked notes ==========

class Majority:
    """
    "Majority" mode: hold for the minority, a plucked note for the majority.

    The drone in a continuous performance comes from the notes that most of the
    picture is playing. A colour covering half the frame is one voice held at a
    fixed level, and it never stops. Here those voices are plucked instead.

    A majority voice fires when it starts sounding, or when its level moves by
    more than `change` (the same threshold change mode uses) from the level it
    last fired at. It holds for HOLD seconds, then decays with the `note_len`
    time constant, and stays quiet until something really moves. Voices played by
    a minority of cells are left alone and keep sustaining, so a single bright
    spot is still expressive rather than a click.

    A voice counts as a majority note when it is playing at least `majority` of
    the sounding cells (0..1), or, when that number is above 1, at least that
    many cells.

    The pluck does not fall to silence: it decays to `bed`, a quiet sustain, so
    the picture keeps a soft cushion of sound underneath while the drone is gone.
    `bed=0` gives the old behaviour, where a static scene eventually went silent.
    """

    HOLD = 0.08     # seconds at full level before the pluck starts to decay
    SMOOTH = 0.18   # seconds of smoothing on the level, so frame noise is not a change

    def __init__(self, n_voices):
        self.n = int(n_voices)
        self.reset()

    def reset(self):
        self.env = np.ones(self.n)          # 1 = not touched, < 1 = decaying
        self.ref = np.zeros(self.n)         # level this voice fired at
        self.until = np.zeros(self.n)       # end of the short hold
        self.is_maj = np.zeros(self.n, dtype=bool)
        self.level = None
        self.t = None

    def update(self, L, R, cells, idx, now, exposure=0.35, gate=0.03, gamma=1.7,
               change=0.12, note_len=0.5, majority=0.25, bed=0.18):
        dt = 0.0 if self.t is None else max(0.0, now - self.t)
        self.t = now

        # which voices are in the majority, by how many cells are playing them
        idx = np.asarray(idx).ravel()
        amp = _amplitudes(cells["luma"].ravel(), exposure, gate, gamma)
        playing = (idx >= 0) & (amp > 0)
        count = np.bincount(idx[playing], minlength=self.n).astype(float)
        active = max(int(playing.sum()), 1)
        if majority > 1.0:                                  # given as a cell count
            is_maj = count >= majority
        else:                                               # given as a share of the cells
            is_maj = (count > 0) & (count / active >= max(majority, 1e-9))

        # let the previous plucks die away, then decide whether anything fires now.
        # They fall to `bed`, not to zero: the pluck is the attack, and what is
        # left is a quiet sustain, so a still picture keeps a soft bed of sound
        # instead of going silent.
        floor = min(max(bed, 0.0), 0.95)
        decay = np.exp(-dt / max(note_len, 1e-3))
        self.env = np.where(now >= self.until,
                            floor + (self.env - floor) * decay, self.env)

        # a short smoothing on the level: camera noise jitters it by a few percent
        # every frame, and without this every jitter that crosses the threshold
        # would be a new pluck, which is the drone coming back in slow motion
        level = np.maximum(L, R)
        if self.level is None or self.level.shape != level.shape:
            self.level = level.copy()
        else:
            self.level += (level - self.level) * (1.0 - np.exp(-dt / self.SMOOTH))
        level = self.level

        step = np.maximum(0.03, change * self.ref)
        fire = is_maj & ((level > self.ref + step) | (~self.is_maj & (level > 1e-3)))
        # hysteresis: it must fall well below the level it fired at, and then climb
        # back, before it plucks again. Without this, camera noise around a
        # threshold would fire every frame and the drone would come straight back.
        quieter = is_maj & ~fire & (level < self.ref - 2.0 * step)
        self.ref = np.where(quieter, level + step, self.ref)
        self.ref = np.where(fire, level, self.ref)
        self.env = np.where(fire, 1.0, self.env)
        self.until = np.where(fire, now + self.HOLD, self.until)

        self.is_maj = is_maj
        self.env = np.where(is_maj, self.env, 1.0)   # stops being a majority: hold again
        self.ref = np.where(is_maj, self.ref, 0.0)
        return L * self.env, R * self.env


# ============================================================ the voice bank =
# -------------------------------------------------------------- sound -------

class Bank:
    """
    A fixed set of oscillators, one per note. Continuous phase, smoothed gain.

    Notes are never retriggered: a colour change slides the gain up and down
    instead, which is what stops it sounding like a swarm of clicks. Attack is
    fast (~30 ms) and release slow (~250 ms), so the thing breathes like a pad.
    """

    def __init__(self, freqs, sr, attack=0.03, release=0.25,
                 harmonics=(1.0, 0.20, 0.08), master=0.5, glide=0.06):
        self.sr = int(sr)
        self.f = np.asarray(freqs, dtype=float)
        self.n = len(self.f)
        self.inc = 2.0 * np.pi * self.f / self.sr
        self.phase = np.zeros(self.n)
        self.gainL = np.zeros(self.n)
        self.gainR = np.zeros(self.n)
        self.attack = float(attack)
        self.release = float(release)
        self.harm = np.asarray(harmonics, dtype=float)
        self.master = float(master)
        self.f_target = self.f.copy()      # set_freqs() moves this; the voices glide to it
        self.glide = float(glide)

    def set_freqs(self, freqs):
        """retune the voices (the key or scale changed); slide smoothly, no clicks"""
        f_new = np.asarray(freqs, dtype=float)
        if f_new.shape != self.f.shape:
            old_n = self.n
            new_n = len(f_new)
            self.n = new_n
            self.f = f_new.copy()
            self.f_target = f_new.copy()
            self.inc = 2.0 * np.pi * self.f / self.sr
            phase = np.zeros(new_n)
            gainL = np.zeros(new_n)
            gainR = np.zeros(new_n)
            keep = min(old_n, new_n)
            phase[:keep] = self.phase[:keep]
            gainL[:keep] = self.gainL[:keep]
            gainR[:keep] = self.gainR[:keep]
            self.phase, self.gainL, self.gainR = phase, gainL, gainR
        else:
            self.f_target = f_new

    def _coef(self, n):
        """one-pole coefficient for a block of n samples"""
        na = 1.0 if self.attack <= 1e-4 else 1.0 - np.exp(-n / (self.attack * self.sr))
        nr = 1.0 if self.release <= 1e-4 else 1.0 - np.exp(-n / (self.release * self.sr))
        return na, nr

    def _smooth(self, gain, target, n):
        na, nr = self._coef(n)
        moving = target > gain
        return gain + (target - gain) * np.where(moving, na, nr)

    def render(self, targetL, targetR, n):
        """Return (n, 2) float32 audio for the next n samples."""
        if len(targetL) != self.n or len(targetR) != self.n:
            return np.zeros((n, 2), dtype=np.float32)

        if not np.array_equal(self.f, self.f_target):
            if self.glide <= 1e-4:
                self.f = self.f_target.copy()
            else:
                self.f = self.f + (self.f_target - self.f) * (1.0 - np.exp(-n / (self.glide * self.sr)))
            self.inc = 2.0 * np.pi * self.f / self.sr
        g0L, g0R = self.gainL, self.gainR
        g1L = self._smooth(g0L, np.asarray(targetL, float), n)
        g1R = self._smooth(g0R, np.asarray(targetR, float), n)
        self.gainL, self.gainR = g1L, g1R

        ramp = np.linspace(0.0, 1.0, n, endpoint=False)[None, :]
        gL = g0L[:, None] + (g1L - g0L)[:, None] * ramp      # no zipper noise
        gR = g0R[:, None] + (g1R - g0R)[:, None] * ramp

        steps = np.arange(1, n + 1)[None, :]
        ph = self.phase[:, None] + self.inc[:, None] * steps
        self.phase = (self.phase + self.inc * n) % (2.0 * np.pi)

        osc = np.zeros_like(ph)
        for k, w in enumerate(self.harm, start=1):
            if w:
                osc += w * np.sin(ph * k)

        out = np.empty((n, 2), dtype=float)
        out[:, 0] = (gL * osc).sum(axis=0)
        out[:, 1] = (gR * osc).sum(axis=0)

        out = np.tanh(out * 1.2) * self.master                  # soft ceiling
        return out.astype(np.float32)


# ====================================================== offline: video -> wav =

SR = 48000          # sample rate of the rendered wav
FPS = 30            # how many colours per second the renderer steps through
BLOCK = 512         # voices are rendered in blocks of this many samples


def hsv_frames(h, s, v):
    """h in degrees (array or scalar), s and v in 0..1 -> uint8 (H,W,3) sRGB."""
    h = np.atleast_1d(np.asarray(h, dtype=float))
    n = h.size
    c = np.clip(np.asarray(v, dtype=float) * np.asarray(s, dtype=float), 0, 1)
    hp = (h % 360.0) / 60.0
    x = c * (1 - np.abs(hp % 2 - 1))
    m = np.clip(np.asarray(v, dtype=float), 0, 1) - c
    z = np.zeros(n)
    r = np.select([hp < 1, hp < 2, hp < 3, hp < 4, hp < 5, hp <= 6], [c, x, z, z, x, c])
    g = np.select([hp < 1, hp < 2, hp < 3, hp < 4, hp < 5, hp <= 6], [x, c, c, x, z, z])
    b = np.select([hp < 1, hp < 2, hp < 3, hp < 4, hp < 5, hp <= 6], [z, z, x, c, c, x])
    m = np.atleast_1d(m)
    rgb = np.stack([r, g, b], axis=1) + m[:, None]
    return (np.clip(rgb, 0, 1) * 255).astype(np.uint8), z.shape[0]


def demo_frames(dur):
    """A test pattern in four movements, so you can hear each design choice."""
    t = 0.0
    dt = 1.0 / FPS
    while t < dur:
        img = np.zeros((240, 320, 3), np.uint8)
        if t < 7.5:                                # hue sweep: a rising run
            col, _ = hsv_frames(t / 7.5 * 360, 1.0, 0.55)
            img[:] = col
        elif t < 11:                               # brightness ramp: a swell
            k = np.sin((t - 7.5) / 3.5 * np.pi) ** 2
            col, _ = hsv_frames(300, 1.0, 0.05 + 0.6 * k)
            img[:] = col
        elif t < 15:                               # two colours, left and right
            l, _ = hsv_frames(0, 1.0, 0.6)         # red
            r, _ = hsv_frames(220, 1.0, 0.6)       # blue
            img[:, :160] = l
            img[:, 160:] = r
        else:                                      # fade to black: silence
            k = max(0.0, 1 - (t - 15) / 2)
            col, _ = hsv_frames(140, 0.6, 0.6 * k)
            img[:] = col
        yield img
        t += dt


def image_frames(path, seconds):
    import cv2
    img = cv2.imread(path)
    if img is None:
        sys.exit(f"cannot read {path}")
    img = np.ascontiguousarray(img[..., ::-1])     # OpenCV gives BGR; analyse() wants RGB
    for _ in range(int(seconds * FPS)):
        yield img


def video_frames(path):
    import cv2
    cap = cv2.VideoCapture(path)
    while True:
        ok, img = cap.read()
        if not ok:
            break
        yield np.ascontiguousarray(img[..., ::-1])  # BGR -> RGB
    cap.release()


# --------------------------------------------------------------- rendering --

def render_offline(frames, out, root=48, octaves=3, scale="pentatonic-major",
           gy=6, gx=8, exposure=0.35, gate=0.03, gamma=1.7, master=0.8,
           brightness="value", mode="hybrid", change=0.12, note_len=0.5,
           retrigger=0.08, tuning="scriabin", key_hold=1.0, row_octaves=True,
           majority=0.25, bed=0.18, drone_max_note=60, octave_shift=0,
           attack=0.03, release=0.25, glide=0.06):
    from scipy.io import wavfile
    tuner = Tuner(gy, gx, root, octaves, scale, row_octaves)
    notes = tuner.notes + 12 * octave_shift
    bank = Bank(hz(notes), SR, attack=attack, release=release, master=master, glide=glide)

    spf = SR // FPS                        # samples per video frame
    chunks = []
    state = new_mode_state(gy, gx, len(notes), mode)

    for i, fr in enumerate(frames):
        cells = analyse(fr, gy, gx, exposure, brightness)
        amp = _amplitudes(cells["luma"], exposure, gate, gamma)
        idx = tuner.update(cells, amp, i / FPS, tuning, key_hold, row_octaves)
        notes = tuner.notes + 12 * octave_shift
        bank.set_freqs(hz(notes))
        state["notes"] = notes
        L, R = mode_targets(state, mode, cells, idx, i / FPS, len(notes),
                            exposure, gate, gamma, change, note_len, retrigger,
                            majority, bed, drone_max_note=drone_max_note + 12 * octave_shift)
        written = 0
        while written < spf:
            n = min(BLOCK, spf - written)
            chunks.append(bank.render(L, R, n))
            written += n
        if i % FPS == 0:
            active = " ".join(note_name(notes[j]) for j in np.argsort(-(L + R))[:3]
                              if (L + R)[j] > 0.01) or "-"
            kt = tuner.key_text(tuning)
            print(f"  t={i / FPS:5.1f}s  {kt.split('   ')[0] + '  ' if kt else ''}loudest: {active}")

    audio = np.concatenate(chunks)
    peak = float(np.abs(audio).max())
    rms = float(np.sqrt((audio ** 2).mean()))
    print(f"peak {peak:.3f}   rms {rms:.4f}")
    wavfile.write(out, SR, (audio * 32767).astype(np.int16))
    print("wrote", out)
    return audio


# ----------------------------------------------------- the four note modes ----

NOTE_MODES = ["hybrid", "continuous", "change", "majority"]
MODE_LABELS = {
    "hybrid":     "HYBRID (bass drone + triggered upper notes)",
    "continuous": "HOLD (a colour keeps sounding)",
    "change":     "TRIGGER (a note on colour change)",
    "majority":   "MAJORITY PLUCK (only majority notes decay)",
}
MODE_SHORT = {
    "hybrid":     "Hybrid (Drone + Trigger)",
    "continuous": "Hold (Continuous)",
    "change":     "Trigger (On Change)",
    "majority":   "Majority Pluck",
}


def new_mode_state(gy, gx, n_voices, mode=None):
    return {"trigger": Trigger(gy, gx, n_voices),
            "majority": Majority(n_voices),
            "mode": mode, "notes": np.arange(n_voices)}


def mode_targets(state, mode, cells, idx, now, n_voices,
                 exposure=0.35, gate=0.03, gamma=1.7,
                 change=0.12, note_len=0.5, retrigger=0.08, majority=0.25,
                 bed=0.18, drone_max_note=60):
    """Per-voice L/R targets for whichever note mode is selected.

    One function so the live loop and the offline renderer cannot drift apart.
    """
    gy, gx = cells["luma"].shape
    if (state["trigger"].gy != gy or state["trigger"].gx != gx
            or state["trigger"].n != n_voices):
        state["trigger"] = Trigger(gy, gx, n_voices)
    if state["majority"].n != n_voices:
        state["majority"] = Majority(n_voices)

    if state["mode"] != mode:            # re-learn the scene after a mode switch
        if mode in ("change", "hybrid"):
            state["trigger"].reset()
        elif mode == "majority":
            state["majority"].reset()
        state["mode"] = mode

    if mode == "hybrid":
        notes = np.asarray(state.get("notes", np.arange(n_voices)))
        if len(notes) != n_voices:
            notes = np.arange(n_voices)
        drone_mask = notes <= drone_max_note
        trigger_mask = ~drone_mask
        drone_idx = np.where(drone_mask[np.clip(idx, 0, n_voices - 1)], idx, -1)
        Ld, Rd = cells_to_targets(cells, n_voices, exposure, gate, gamma, drone_idx)
        Lt, Rt = state["trigger"].update(cells, now, change, note_len, retrigger,
                                         exposure, gate, gamma, idx, trigger_mask)
        return Ld + Lt, Rd + Rt

    if mode == "change":
        return state["trigger"].update(cells, now, change, note_len, retrigger,
                                       exposure, gate, gamma, idx)

    L, R = cells_to_targets(cells, n_voices, exposure, gate, gamma, idx)
    if mode == "majority":
        return state["majority"].update(L, R, cells, idx, now, exposure, gate, gamma,
                                        change, note_len, majority, bed)
    return L, R


# ============================================================== the live loop =
class Shared:
    """The one place the two loops touch."""

    def __init__(self, n_voices, notes=None):
        self.notes = notes              # MIDI note per voice; changes with the key
        self.idx = None                 # voice per cell, -1 = silent
        self.key_text = None
        self.key_bgr = None
        self.L = np.zeros(n_voices)
        self.R = np.zeros(n_voices)
        self.frame = None
        self.cells = None
        self.fired = None       # per-cell time of last trigger ("change" mode)


def vision_loop(cap, cfg, shared, stop, cv2, shared_lock):
    tuner = Tuner(cfg.gy, cfg.gx, cfg.root, cfg.octaves, cfg.scale, not cfg.no_row_octaves)
    notes = tuner.notes
    period = 1.0 / cfg.fps
    last_print = 0.0
    state = new_mode_state(cfg.gy, cfg.gx, len(notes), cfg.mode)
    while not stop.is_set():
        t0 = time.time()

        # camera-driver changes requested by the sliders are applied here, on
        # the thread that owns the camera (VideoCapture is not thread-safe)
        with shared_lock:
            pending = dict(cfg.pending)
            cfg.pending.clear()
        for name, value in pending.items():
            prop = {"brightness": cv2.CAP_PROP_BRIGHTNESS,
                    "exposure": cv2.CAP_PROP_EXPOSURE}[name]
            cap.set(prop, value)

        ok, frame = cap.read()
        if not ok:
            time.sleep(0.02)
            continue
        # mirror / turn the picture over. This happens before the analysis, so
        # the sound follows what you see: panning stays put relative to the image
        if cfg.flip:
            frame = cv2.flip(frame, 1)
        if getattr(cfg, "flip_v", False):
            frame = cv2.flip(frame, 0)
        if abs(cfg.gain - 1.0) > 1e-3:
            # software brightness: works on every camera, and the preview shows
            # exactly the picture the sound is being made from
            frame = cv2.convertScaleAbs(frame, alpha=cfg.gain)

        # Snapshot live grid and tuning parameters so one frame stays consistent
        gy = max(2, int(cfg.gy))
        gx = max(2, int(cfg.gx))
        root = int(cfg.root)
        octaves = int(cfg.octaves)
        scale = cfg.scale
        row_octaves = not cfg.no_row_octaves

        tuner.configure(gy, gx, root, octaves, scale, row_octaves)

        # OpenCV frames are BGR; the analysis wants RGB (the preview keeps BGR)
        cells = analyse(np.ascontiguousarray(frame[..., ::-1]),
                        gy, gx, cfg.exposure, cfg.brightness)
        amp = _amplitudes(cells["luma"], cfg.exposure, cfg.gate, cfg.gamma)
        idx = tuner.update(cells, amp, t0, cfg.tuning, cfg.key_hold, row_octaves)
        notes = tuner.notes + 12 * cfg.octave_shift
        state["notes"] = notes
        L, R = mode_targets(state, cfg.mode, cells, idx, t0, len(notes),
                            cfg.exposure, cfg.gate, cfg.gamma,
                            cfg.change, cfg.note_len, cfg.retrigger, cfg.majority,
                            cfg.bed, cfg.drone_max_note + 12 * cfg.octave_shift)
        fired = state["trigger"].last.copy() if cfg.mode in ("change", "hybrid") else None

        shared.notes = notes
        shared.idx = idx
        shared.key_text = tuner.key_text(cfg.tuning)
        shared.key_bgr = KEY_BGR[tuner.key] if cfg.tuning == "scriabin" else None
        shared.fired = fired
        shared.L, shared.R = L, R
        shared.cells = cells
        if cfg.preview:
            shared.frame = frame

        if cfg.verbose and t0 - last_print > 0.5:
            last_print = t0
            top = np.argsort(-(L + R))[:3]
            print("  ".join(f"{note_name(notes[j])}:{(L + R)[j]:.2f}"
                            for j in top if (L + R)[j] > 0.01) or "-")

        dt = time.time() - t0
        if dt < period:
            time.sleep(period - dt)


def draw_preview(cv2, frame, cells, notes, gy, gx, info=(), flash=None, idx=None,
                 key_text=None, key_bgr=None):
    h, w = frame.shape[:2]
    out = frame.copy()

    if idx is not None:
        gy, gx = idx.shape
    elif cells is not None and "luma" in cells:
        gy, gx = cells["luma"].shape

    has_flash = flash is not None and flash.shape == (gy, gx)
    cell_w = w / max(gx, 1)
    cell_h = h / max(gy, 1)
    show_labels = cell_w >= 24 and cell_h >= 16
    font_scale = min(0.45, max(0.24, cell_w / 135.0))
    txt_y_off = max(11, int(18 * (font_scale / 0.45)))

    for j in range(gy):
        for i in range(gx):
            y0, y1 = int(h * j / gy), int(h * (j + 1) / gy)
            x0, x1 = int(w * i / gx), int(w * (i + 1) / gx)
            k = -1 if idx is None else int(idx[j, i])
            if has_flash and flash[j, i]:
                cv2.rectangle(out, (x0 + 1, y0 + 1), (x1 - 1, y1 - 1), (0, 255, 255), 2)
            cv2.rectangle(out, (x0, y0), (x1, y1), (255, 255, 255), 1)
            if show_labels:
                label = "grey" if (k < 0 or k >= len(notes)) else note_name(notes[k])
                cv2.putText(out, label, (x0 + 3, y0 + txt_y_off),
                            cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 0, 0), 2)
                cv2.putText(out, label, (x0 + 3, y0 + txt_y_off),
                            cv2.FONT_HERSHEY_SIMPLEX, font_scale, (255, 255, 255), 1)
    if key_text and key_bgr is not None:
        # Minimal key indicator: show the colour swatch only, no key/colour label.
        cv2.rectangle(out, (8, 8), (34, 34), key_bgr, -1)
        cv2.rectangle(out, (8, 8), (34, 34), (255, 255, 255), 1)
    for k, line in enumerate(info):
        y = h - 10 - 18 * (len(info) - 1 - k)
        cv2.putText(out, line, (8, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
        cv2.putText(out, line, (8, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    return out


# ============================================================ popup settings ==

WINDOW = "colour"
SETTINGS_WINDOW = "colour settings"
MODE_BAR = "Note Trigger Mode"
MIRROR_BAR = "Horizontal Mirror Flip"


def _cam_exposure_range():
    # Windows (DirectShow) uses log2 seconds; Linux (V4L2) uses 100 us units
    return (-13.0, -1.0) if sys.platform == "win32" else (10.0, 1000.0)


def _wrap_text(text, max_chars=104):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class SettingsPopup:
    """
    Popup settings window with full setting names, logical grouping, live value
    readouts, and a plain-English description card for every setting.
    """

    PANEL_W = 960
    PANEL_H = 122

    def __init__(self, cv2, cfg, cap, lock, shared):
        self.cv2 = cv2
        self.cfg = cfg
        self.cap = cap
        self.lock = lock
        self.shared = shared
        self.selected = 0
        self.ready = False

        base = cfg.exposure
        cfg.base_exposure = base
        lo, hi = cfg.cam_brightness_range
        cur_bri = cap.get(cv2.CAP_PROP_BRIGHTNESS)
        cam_bri_init = 50 if not (lo <= cur_bri <= hi) or hi == lo else (cur_bri - lo) / (hi - lo) * 100
        elo, ehi = _cam_exposure_range()
        cam_exp_init = 50 if cfg.cam_exposure is None else (cfg.cam_exposure - elo) / (ehi - elo) * 100

        self._cam_bri_pct = int(round(min(max(cam_bri_init, 0), 100)))
        self._cam_exp_pct = int(round(min(max(cam_exp_init, 0), 100)))

        def queue(name, value):
            with lock:
                cfg.pending[name] = value
            cfg.cam_touched = True

        def set_cam_bri(v):
            self._cam_bri_pct = int(v)
            queue("brightness", lo + (hi - lo) * v / 100.0)

        def set_cam_exp(v):
            self._cam_exp_pct = int(v)
            queue("exposure", elo + (ehi - elo) * v / 100.0)

        # Ordered logically:
        # 1. Audio & Mode -> 2. Voice Envelope & Glide -> 3. Pitch & Scale -> 4. Light & Loudness -> 5. Grid & Camera
        self.specs = [
            # --- 1. Audio & Note Mode ---
            {
                "cat": "1. Audio & Note Mode",
                "name": "Master Output Volume %",
                "init": cfg.master * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "master", v / 100.0),
                "fmt": lambda: f"{cfg.master * 100:.0f}%",
                "desc": "Overall audio volume sent to your speakers (0% = silent, 100% = full output).",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": MODE_BAR,
                "init": NOTE_MODES.index(cfg.mode),
                "top": len(NOTE_MODES) - 1,
                "set": lambda v: setattr(cfg, "mode", NOTE_MODES[int(v)]),
                "fmt": lambda: f"{NOTE_MODES.index(cfg.mode)} - {MODE_SHORT[cfg.mode]}",
                "desc": "0: Hybrid (bass drone + triggered highs) | 1: Hold | 2: Trigger on change | 3: Majority pluck.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Hybrid Drone Ceiling Note",
                "init": cfg.drone_max_note,
                "top": 72,
                "set": lambda v: setattr(cfg, "drone_max_note", max(36, int(v))),
                "fmt": lambda: f"MIDI {cfg.drone_max_note} ({note_name(cfg.drone_max_note)})",
                "desc": "Hybrid mode: notes at or below this pitch sustain as a bass drone; higher notes trigger on change.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Colour Change Threshold %",
                "init": cfg.change * 100,
                "top": 60,
                "set": lambda v: setattr(cfg, "change", max(v, 2) / 100.0),
                "fmt": lambda: f"{cfg.change * 100:.0f}%",
                "desc": "Trigger & Majority modes: how much a tile's colour must shift before firing a new note.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Note Decay Time (0.1s)",
                "init": cfg.note_len * 10,
                "top": 50,
                "set": lambda v: setattr(cfg, "note_len", max(v, 1) / 10.0),
                "fmt": lambda: f"{cfg.note_len:.1f} seconds",
                "desc": "Trigger & Majority modes: how long a triggered note rings out before fading away.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Retrigger Cooldown (0.01s)",
                "init": cfg.retrigger * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "retrigger", max(v, 1) / 100.0),
                "fmt": lambda: f"{cfg.retrigger:.2f} seconds",
                "desc": "Trigger & Hybrid modes: minimum pause before the same grid tile can fire another note.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Majority Area Threshold %",
                "init": cfg.majority * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "majority", v / 100.0),
                "fmt": lambda: f"{cfg.majority * 100:.0f}% of active tiles",
                "desc": "Majority mode: share of active tiles a note must cover to be plucked instead of held continuously.",
            },
            {
                "cat": "1. Audio & Note Mode",
                "name": "Majority Sustain Bed %",
                "init": cfg.bed * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "bed", v / 100.0),
                "fmt": lambda: "Off (0%)" if cfg.bed < 0.005 else f"{cfg.bed * 100:.0f}%",
                "desc": "Majority mode: soft background sustain kept after a majority pluck decays (0% = full silence).",
            },
            # --- 2. Voice Envelope & Glide ---
            {
                "cat": "2. Voice Envelope & Glide",
                "name": "Voice Attack Time (0.01s)",
                "init": cfg.attack * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "attack", int(v) / 100.0),
                "fmt": lambda: f"{cfg.attack * 1000:.0f} ms ({cfg.attack:.2f}s)",
                "desc": "How quickly a voice swells to full volume when a colour appears or fires (0 ms = punchy, higher = soft pad).",
            },
            {
                "cat": "2. Voice Envelope & Glide",
                "name": "Voice Release Time (0.01s)",
                "init": cfg.release * 100,
                "top": 200,
                "set": lambda v: setattr(cfg, "release", int(v) / 100.0),
                "fmt": lambda: f"{cfg.release * 1000:.0f} ms ({cfg.release:.2f}s)",
                "desc": "How smoothly a voice fades out when a colour disappears or dims (higher = lush, overlapping tail).",
            },
            {
                "cat": "2. Voice Envelope & Glide",
                "name": "Pitch Glide Time (0.01s)",
                "init": cfg.glide * 100,
                "top": 100,
                "set": lambda v: setattr(cfg, "glide", int(v) / 100.0),
                "fmt": lambda: f"{cfg.glide * 1000:.0f} ms ({cfg.glide:.2f}s)",
                "desc": "Portamento slide time when retuning voices during a musical key or scale change (0 ms = instant jump).",
            },
            # --- 3. Pitch, Scale & Tuning ---
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Musical Scale",
                "init": SCALE_NAMES.index(cfg.scale),
                "top": len(SCALE_NAMES) - 1,
                "set": lambda v: setattr(cfg, "scale", SCALE_NAMES[int(v)]),
                "fmt": lambda: f"{SCALE_NAMES.index(cfg.scale)} - {SCALE_LABELS[cfg.scale]}",
                "desc": "0: Pentatonic Major | 1: Pentatonic Minor | 2: Major | 3: Minor | 4: Chromatic (all 12 notes).",
            },
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Root Note (C1 to C5)",
                "init": cfg.root - 24,
                "top": 48,
                "set": lambda v: setattr(cfg, "root", int(v) + 24),
                "fmt": lambda: f"{note_name(cfg.root)} (MIDI {cfg.root})",
                "desc": "Lowest base note of the scale before octave transpose (default: C3 / MIDI 48).",
            },
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Master Octave Transpose",
                "init": cfg.octave_shift + 3,
                "top": 6,
                "set": lambda v: setattr(cfg, "octave_shift", int(v) - 3),
                "fmt": lambda: f"{cfg.octave_shift:+d} octaves",
                "desc": "Shifts the pitch of every note up or down by whole octaves (-3 to +3 octaves).",
            },
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Pitch Tuning System",
                "init": 1 if cfg.tuning == "scriabin" else 0,
                "top": 1,
                "set": lambda v: setattr(cfg, "tuning", "scriabin" if v else "hue"),
                "fmt": lambda: "1 - Scriabin Colour Keys" if cfg.tuning == "scriabin" else "0 - Hue Spectrum",
                "desc": "0: Hue Spectrum spreads rainbow across a fixed scale | 1: Scriabin Keys sets key from dominant colour.",
            },
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Scriabin Key Hold (0.1s)",
                "init": cfg.key_hold * 10,
                "top": 50,
                "set": lambda v: setattr(cfg, "key_hold", v / 10.0),
                "fmt": lambda: f"{cfg.key_hold:.1f} seconds",
                "desc": "Scriabin mode: seconds a new dominant colour must stay in view before changing musical key.",
            },
            {
                "cat": "3. Pitch, Scale & Tuning",
                "name": "Vertical Row Octaves",
                "init": 0 if cfg.no_row_octaves else 1,
                "top": 1,
                "set": lambda v: setattr(cfg, "no_row_octaves", not bool(v)),
                "fmt": lambda: "Off (0)" if cfg.no_row_octaves else "On (1 - Top = Higher)",
                "desc": "When On (1), tiles higher in the camera frame play higher musical octaves.",
            },
            # --- 4. Light & Loudness Response ---
            {
                "cat": "4. Light & Loudness",
                "name": "Light Sensitivity Gain %",
                "init": base / max(cfg.exposure, 1e-6) * 100,
                "top": 400,
                "set": lambda v: setattr(cfg, "exposure", base / (max(v, 10) / 100.0)),
                "fmt": lambda: f"{base / max(cfg.exposure, 1e-6) * 100:.0f}% (exposure {cfg.exposure:.2f})",
                "desc": "Boosts how easily dim colours reach full volume (higher % makes dark rooms louder).",
            },
            {
                "cat": "4. Light & Loudness",
                "name": "Brightness Calculation",
                "init": 1 if cfg.brightness == "luma" else 0,
                "top": 1,
                "set": lambda v: setattr(cfg, "brightness", "luma" if v else "value"),
                "fmt": lambda: "1 - Perceived Luma" if cfg.brightness == "luma" else "0 - HSV Value (Equal)",
                "desc": "0: HSV Value treats all vivid colours as equally loud | 1: Perceived Luma weights green louder.",
            },
            {
                "cat": "4. Light & Loudness",
                "name": "Loudness Curve Gamma %",
                "init": cfg.gamma * 100,
                "top": 300,
                "set": lambda v: setattr(cfg, "gamma", max(v, 20) / 100.0),
                "fmt": lambda: f"{cfg.gamma * 100:.0f}% (gamma {cfg.gamma:.2f})",
                "desc": "Shapes the brightness-to-volume curve (higher values increase contrast between dim and bright).",
            },
            {
                "cat": "4. Light & Loudness",
                "name": "Silence Noise Gate %",
                "init": cfg.gate * 100,
                "top": 20,
                "set": lambda v: setattr(cfg, "gate", v / 100.0),
                "fmt": lambda: f"{cfg.gate * 100:.0f}%",
                "desc": "Minimum brightness required to make sound; dark areas below this stay silent.",
            },
            # --- 5. Grid Tiles & Camera ---
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Grid Tile Rows",
                "init": cfg.gy,
                "top": 24,
                "set": lambda v: setattr(cfg, "gy", max(2, int(v))),
                "fmt": lambda: f"{cfg.gy} rows ({cfg.gy * cfg.gx} total tiles)",
                "desc": "Number of vertical tile rows dividing the image (2 to 24 rows; default 6).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Grid Tile Columns",
                "init": cfg.gx,
                "top": 32,
                "set": lambda v: setattr(cfg, "gx", max(2, int(v))),
                "fmt": lambda: f"{cfg.gx} columns ({cfg.gy * cfg.gx} total tiles)",
                "desc": "Number of horizontal tile columns dividing the image (2 to 32 columns; default 8).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Software Image Brightness %",
                "init": cfg.gain * 100,
                "top": 400,
                "set": lambda v: setattr(cfg, "gain", max(v, 0) / 100.0),
                "fmt": lambda: f"{cfg.gain * 100:.0f}% (x{cfg.gain:.2f})",
                "desc": "Multiplies video brightness in software before colour analysis (works with every camera).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Webcam Driver Brightness",
                "init": self._cam_bri_pct,
                "top": 100,
                "set": set_cam_bri,
                "fmt": lambda: f"{self._cam_bri_pct}%",
                "desc": "Adjusts your webcam's built-in hardware brightness control (if supported by driver).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Webcam Driver Exposure",
                "init": self._cam_exp_pct,
                "top": 100,
                "set": set_cam_exp,
                "fmt": lambda: f"{self._cam_exp_pct}%",
                "desc": "Adjusts webcam hardware shutter exposure (active when auto-exposure lock is enabled).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": MIRROR_BAR,
                "init": 1 if cfg.flip else 0,
                "top": 1,
                "set": lambda v: setattr(cfg, "flip", bool(v)),
                "fmt": lambda: "On (1)" if cfg.flip else "Off (0)",
                "desc": "Mirrors the video left-to-right like a selfie camera (also toggled with the F key).",
            },
            {
                "cat": "5. Grid Tiles & Camera",
                "name": "Vertical Upside-Down Flip",
                "init": 1 if getattr(cfg, "flip_v", False) else 0,
                "top": 1,
                "set": lambda v: setattr(cfg, "flip_v", bool(v)),
                "fmt": lambda: "On (1)" if getattr(cfg, "flip_v", False) else "Off (0)",
                "desc": "Turns the video upside down for inverted or overhead-mounted cameras.",
            },
        ]

        self._name_to_idx = {s["name"]: idx for idx, s in enumerate(self.specs)}
        cv2.namedWindow(SETTINGS_WINDOW, cv2.WINDOW_AUTOSIZE)
        cv2.imshow(SETTINGS_WINDOW, self.render())

        for idx, spec in enumerate(self.specs):
            init = int(round(min(max(spec["init"], 0), spec["top"])))

            def make_cb(i, fn):
                def _cb(v):
                    if not self.ready:
                        return
                    fn(v)
                    self.selected = i
                return _cb

            cv2.createTrackbar(spec["name"], SETTINGS_WINDOW, init, int(spec["top"]),
                               make_cb(idx, spec["set"]))

        self.ready = True

    def select_step(self, delta):
        self.selected = (self.selected + delta) % len(self.specs)

    def sync_bar(self, bar_name, pos):
        if bar_name in self._name_to_idx:
            self.selected = self._name_to_idx[bar_name]
        try:
            self.cv2.setTrackbarPos(bar_name, SETTINGS_WINDOW, int(pos))
        except self.cv2.error:
            pass

    def render(self):
        cv2 = self.cv2
        img = np.full((self.PANEL_H, self.PANEL_W, 3), 26, dtype=np.uint8)

        # Header bar
        cv2.rectangle(img, (0, 0), (self.PANEL_W, 28), (45, 48, 56), -1)
        cv2.putText(img, "COLOUR TO SOUND - SETTINGS & DESCRIPTIONS", (12, 19),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.54, (240, 245, 255), 1, cv2.LINE_AA)
        cv2.putText(img, "Drag any slider below  |  [ / ] Browse descriptions  |  S Close",
                    (self.PANEL_W - 445, 19),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.44, (185, 195, 210), 1, cv2.LINE_AA)

        # Highlighted active setting card
        spec = self.specs[self.selected]
        cv2.rectangle(img, (10, 35), (self.PANEL_W - 10, 114), (36, 42, 52), -1)
        cv2.rectangle(img, (10, 35), (self.PANEL_W - 10, 114), (95, 175, 245), 1)

        title = f"[{self.selected + 1}/{len(self.specs)}]  {spec['cat']}  >  {spec['name']}"
        val_txt = f"Current: {spec['fmt']()}"
        cv2.putText(img, title, (20, 57),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (120, 215, 255), 1, cv2.LINE_AA)
        cv2.putText(img, val_txt, (self.PANEL_W - 315, 57),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.49, (140, 245, 175), 1, cv2.LINE_AA)

        desc_lines = _wrap_text(spec["desc"], max_chars=108)
        for li, line in enumerate(desc_lines[:2]):
            cv2.putText(img, line, (20, 81 + li * 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.46, (235, 238, 242), 1, cv2.LINE_AA)

        return img

    def overlay_info(self):
        cfg = self.cfg
        head = (f"{MODE_LABELS[cfg.mode]}   grid {cfg.gy}x{cfg.gx} ({cfg.gy * cfg.gx} tiles)"
                f"   mirror {'on' if cfg.flip else 'off'}")
        if cfg.mode == "majority":
            head += ("   majority >= %.0f%%   bed %s" %
                     (cfg.majority * 100,
                      "off" if cfg.bed < 0.005 else "%.0f%%" % (cfg.bed * 100)))
        lines = [
            head,
            "scale %s   root %s   brightness x%.2f   sensitivity x%.2f   gamma %.2f   gate %.2f   volume %.2f"
            % (cfg.scale, note_name(cfg.root), cfg.gain,
               cfg.base_exposure / max(cfg.exposure, 1e-6), cfg.gamma, cfg.gate, cfg.master),
        ]
        if cfg.cam_touched:
            lines.append("camera driver: brightness %.0f, exposure %.1f"
                         % (self.cap.get(self.cv2.CAP_PROP_BRIGHTNESS),
                            self.cap.get(self.cv2.CAP_PROP_EXPOSURE)))
        return lines


# ====================================================================== cli ==

def _grid(spec):
    gy, gx = (int(v) for v in spec.lower().split("x"))
    return max(2, gy), max(2, gx)


def _add_mapping_args(ap, default_octaves=3):
    ap.add_argument("--scale", default="major",
                    choices=sorted(SCALES), help="which notes exist (the scale built on the key)")
    ap.add_argument("--tuning", choices=["scriabin", "hue"], default="scriabin",
                    help="scriabin = colours are Scriabin's circle-of-fifths keys and the majority "
                         "colour sets the key; hue = hue is spread over a fixed scale")
    ap.add_argument("--key-hold", type=float, default=1.0, dest="key_hold",
                    help="scriabin: seconds a new majority colour must hold before the key changes")
    ap.add_argument("--no-row-octaves", action="store_true", dest="no_row_octaves",
                    help="scriabin: don't spread the octaves over the rows (top of the picture = higher)")
    ap.add_argument("--root", type=int, default=48, help="MIDI note of the lowest voice, 48 = C3")
    ap.add_argument("--octave-shift", type=int, default=0, dest="octave_shift",
                    help="transpose the entire instrument by octaves (-3 to +3)")
    ap.add_argument("--octaves", type=int, default=default_octaves)
    ap.add_argument("--grid", default="6x8", help="rows x cols of tiles, e.g. 6x8 or 12x16")
    ap.add_argument("--brightness", choices=["value", "luma"], default="value",
                    help="value = brightest channel (recommended), luma = perceived lightness")
    ap.add_argument("--exposure", type=float, default=0.35, help="pixel brightness that means full volume")
    ap.add_argument("--gate", type=float, default=0.03, help="below this, silence")
    ap.add_argument("--gamma", type=float, default=1.7, help="brightness -> amplitude curve")
    ap.add_argument("--master", type=float, default=0.8, help="output level, 0..1")
    ap.add_argument("--attack", type=float, default=0.03, help="voice attack time in seconds (default 0.03)")
    ap.add_argument("--release", type=float, default=0.25, help="voice release time in seconds (default 0.25)")
    ap.add_argument("--glide", type=float, default=0.06, help="pitch glide time in seconds (default 0.06)")
    ap.add_argument("--mode", choices=NOTE_MODES, default="hybrid",
                    help="hybrid = bass/lower-mid drone plus triggered upper notes; "
                         "continuous = hold: a colour keeps sounding; "
                         "change = trigger: a note fires when a tile changes colour; "
                         "majority = trigger with decay, only for the notes most of the "
                         "picture is playing, so a wall of colour stops droning")
    ap.add_argument("--drone-max-note", type=int, default=60, dest="drone_max_note",
                    help="hybrid mode: highest MIDI note that sustains as the bass/lower-mid drone (60 = C4)")
    ap.add_argument("--change", type=float, default=0.12,
                    help="change mode: how far a tile's colour must move to fire, 0..1 (0.12 = 12%%)")
    ap.add_argument("--note-length", type=float, default=0.5, dest="note_len",
                    help="change mode: seconds for a note to fade (time constant)")
    ap.add_argument("--retrigger", type=float, default=0.08,
                    help="change mode: minimum seconds between two notes from one tile")
    ap.add_argument("--majority", type=float, default=0.25,
                    help="majority mode: a note is a 'majority note' when it plays at least this "
                         "share of the sounding tiles (0.25 = a quarter). Above 1 it is read as a "
                         "tile count instead. Lower = more notes decay = less drone")
    ap.add_argument("--bed", type=float, default=0.18,
                    help="majority mode: the quiet sustain a pluck decays to, as a share of its "
                         "full level (0.18 = about a fifth, audible but clearly soft). 0 stops "
                         "the note entirely, so a still picture goes silent")


def main():
    ap = argparse.ArgumentParser(
        description="Turn colours into notes. Hue picks the pitch, brightness the volume.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    live = sub.add_parser("live", help="play the camera through the speaker, right now")
    live.add_argument("--camera", type=int, default=0, help="camera index, 0 is usually the built-in")
    live.add_argument("--device", type=int, default=None,
                      help="audio output device index, see --list-devices")
    live.add_argument("--list-devices", action="store_true", help="print audio devices and exit")
    live.add_argument("--width", type=int, default=640)
    live.add_argument("--height", type=int, default=480)
    live.add_argument("--fps", type=float, default=30.0, help="how often colours are re-read")
    live.add_argument("--sr", type=int, default=48000)
    live.add_argument("--block", type=int, default=512, help="buffer in samples; raise it if it crackles")
    live.add_argument("--cam-gain", type=float, default=None,
                      help="camera sensor gain, usually 0-255 or 0-100; higher = brighter, noisier")
    live.add_argument("--cam-exposure", type=float, default=None,
                      help="camera shutter: Windows log2 seconds (-6 = 1/64 s, -4 = 1/16 s is "
                           "brighter), Linux in 100 us units (300 = 30 ms)")
    live.add_argument("--gain", type=float, default=1.0,
                      help="software brightness multiplier applied to the picture (1.0 = unchanged); "
                           "also a slider in the settings window")
    live.add_argument("--cam-brightness-range", default=None, metavar="MIN,MAX",
                      help="range of your camera's own brightness setting for the slider; "
                           "default 0,255 (many Windows webcams use -64,64)")
    live.add_argument("--no-sliders", action="store_true", help="preview without the popup settings window")
    live.add_argument("--no-lock", action="store_true",
                      help="let the camera keep auto white balance (it will drift your notes)")
    live.add_argument("--flip", action="store_true",
                      help="mirror the image, like a selfie view; also the Mirror slider and the F key")
    live.add_argument("--flip-v", action="store_true", dest="flip_v",
                      help="turn the image upside down, for cameras mounted inverted")
    live.add_argument("--preview", action="store_true", help="show the grid, labelled with notes")
    live.add_argument("--verbose", action="store_true")
    _add_mapping_args(live, default_octaves=3)

    off = sub.add_parser("render", help="a video, image or test pattern to a wav file")
    src = off.add_mutually_exclusive_group(required=True)
    src.add_argument("--demo", action="store_true", help="the built-in test pattern")
    src.add_argument("--image", help="a still image, held for --seconds")
    src.add_argument("--video", help="a video file")
    off.add_argument("--seconds", type=float, default=8, help="for --image")
    off.add_argument("--out", default="out.wav")
    _add_mapping_args(off, default_octaves=3)

    cfg = ap.parse_args()
    cfg.gy, cfg.gx = _grid(cfg.grid)
    if cfg.cmd == "live":
        lo, hi = (float(v) for v in (cfg.cam_brightness_range or "0,255").split(","))
        cfg.cam_brightness_range = (lo, hi)
        cfg.pending = {}            # camera-driver changes waiting for the vision thread
        cfg.cam_touched = False

    if cfg.cmd == "live":
        run_live(cfg)
    else:
        run_render(cfg)


def run_render(cfg):
    if cfg.demo:
        frames = demo_frames(17)
    elif cfg.image:
        frames = image_frames(cfg.image, cfg.seconds)
    else:
        frames = video_frames(cfg.video)
    render_offline(frames, cfg.out, cfg.root, cfg.octaves, cfg.scale, cfg.gy, cfg.gx,
                   cfg.exposure, cfg.gate, cfg.gamma, cfg.master, cfg.brightness,
                   cfg.mode, cfg.change, cfg.note_len, cfg.retrigger,
                   cfg.tuning, cfg.key_hold, not cfg.no_row_octaves, cfg.majority,
                   cfg.bed, cfg.drone_max_note, cfg.octave_shift,
                   cfg.attack, cfg.release, cfg.glide)


def open_camera(cv2, cfg):
    """
    Open the camera and, unless asked not to, pin white balance and exposure.

    Windows needs CAP_DSHOW explicitly: the default backend often opens the
    device and then returns black frames. Exposure values are in different
    units per platform (see --cam-exposure), so they are only sent when asked.
    """
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(cfg.camera, backend)
    if not cap.isOpened():
        sys.exit("cannot open camera %d. Is another program using it?" % cfg.camera)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
    if not cfg.no_lock:
        cap.set(cv2.CAP_PROP_AUTO_WB, 0)
        cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
        if cfg.cam_exposure is not None:
            cap.set(cv2.CAP_PROP_EXPOSURE, cfg.cam_exposure)
        if cfg.cam_gain is not None:
            cap.set(cv2.CAP_PROP_GAIN, cfg.cam_gain)
    return cap


def run_live(cfg):
    if cfg.list_devices:
        try:
            import sounddevice as sd
        except (ImportError, OSError) as e:
            sys.exit("no audio system available: %s" % e)
        print(sd.query_devices())
        return

    cfg.notes = scale_notes(cfg.root, cfg.octaves, cfg.scale)
    try:
        import cv2
    except ImportError:
        sys.exit("this needs OpenCV:  pip install opencv-python")
    try:
        import sounddevice as sd
    except ImportError:
        sys.exit("this needs the audio bindings:  pip install sounddevice")
    except OSError as e:
        if sys.platform.startswith("linux"):
            sys.exit("PortAudio is missing. Install it with your package manager:\n"
                     "  sudo apt install libportaudio2     (Debian, Ubuntu)\n"
                     "  sudo dnf install portaudio         (Fedora)")
        sys.exit("the audio system could not start: %s" % e)

    cap = open_camera(cv2, cfg)

    shared = Shared(len(cfg.notes), np.array(cfg.notes))
    bank = Bank(hz(cfg.notes), cfg.sr, attack=cfg.attack, release=cfg.release,
                master=cfg.master, glide=cfg.glide)
    stop = threading.Event()
    lock = threading.Lock()

    def callback(outdata, frames, time_info, status):
        if status:
            print(status)
        notes = shared.notes
        L = shared.L
        R = shared.R
        if len(notes) == len(L) == len(R):
            bank.set_freqs(hz(notes))
            outdata[:] = bank.render(L, R, frames)
        else:
            outdata.fill(0.0)

    print("tuning:", "Scriabin colour keys; the majority colour sets the key"
          if cfg.tuning == "scriabin" else "hue spread over the scale")
    print("mode:", MODE_LABELS[cfg.mode])
    print("press Ctrl-C to stop" + (", Esc closes the preview" if cfg.preview else "")
          + (", F mirrors the picture, M cycles the note modes" if cfg.preview else ""))

    popup = None
    settings_open = False
    if cfg.preview and not cfg.no_sliders:
        print("Press S to open/close the popup settings window (with full names & descriptions).")

    th = threading.Thread(target=vision_loop,
                          args=(cap, cfg, shared, stop, cv2, lock), daemon=True)
    th.start()

    try:
        with sd.OutputStream(samplerate=cfg.sr, channels=2, dtype="float32",
                             blocksize=cfg.block, latency="low",
                             device=cfg.device, callback=callback):
            while True:
                bank.master = cfg.master
                bank.attack = cfg.attack
                bank.release = cfg.release
                bank.glide = cfg.glide
                if cfg.preview and shared.frame is not None:
                    cv2.imshow(WINDOW, draw_preview(
                        cv2, shared.frame, shared.cells, shared.notes, cfg.gy, cfg.gx,
                        popup.overlay_info() if popup else (),
                        None if shared.fired is None
                        else (time.time() - shared.fired) < 0.15,
                        shared.idx, shared.key_text, shared.key_bgr))
                    if settings_open and popup is not None:
                        try:
                            if cv2.getWindowProperty(SETTINGS_WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                                settings_open = False
                            else:
                                cv2.imshow(SETTINGS_WINDOW, popup.render())
                        except cv2.error:
                            settings_open = False

                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("s"), ord("S")) and not cfg.no_sliders:
                        if settings_open:
                            try:
                                cv2.destroyWindow(SETTINGS_WINDOW)
                            except cv2.error:
                                pass
                            settings_open = False
                        else:
                            popup = SettingsPopup(cv2, cfg, cap, lock, shared)
                            settings_open = True
                    elif key == ord("[") and settings_open and popup is not None:
                        popup.select_step(-1)
                    elif key == ord("]") and settings_open and popup is not None:
                        popup.select_step(1)
                    elif key == 27:                   # Esc: quit
                        break
                    elif key in (ord("f"), ord("F")):  # f: mirror on/off
                        cfg.flip = not cfg.flip
                        if settings_open and popup is not None:
                            popup.sync_bar(MIRROR_BAR, 1 if cfg.flip else 0)
                    elif key in (ord("m"), ord("M")):  # m: next note mode
                        i = (NOTE_MODES.index(cfg.mode) + 1) % len(NOTE_MODES)
                        cfg.mode = NOTE_MODES[i]
                        if settings_open and popup is not None:
                            popup.sync_bar(MODE_BAR, i)
                        print("mode:", MODE_LABELS[cfg.mode])
                    if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                        break                       # window closed with the X
                else:
                    time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        th.join(timeout=1.0)
        cap.release()
        if cfg.preview:
            cv2.destroyAllWindows()
        print("stopped")


if __name__ == "__main__":
    main()