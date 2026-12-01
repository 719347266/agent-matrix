"""The promo's music, synthesised from scratch (no samples, no third-party recordings): a calm piano-and-pad piece in
F major, 72 BPM, 84 seconds. Ours to use anywhere, commercially included.

    python scripts/music.py public/music.wav            (needs numpy)

Structure follows the picture (src/timeline.ts): pad alone under the opening line, piano arpeggios join when the
product appears, the last chord rings out under the brand.
"""
import sys
import wave

import numpy as np

SR = 44100
BPM = 72.0
BEAT = 60.0 / BPM
LENGTH = 84.0
rng = np.random.default_rng(7)   # fixed seed: the same file every time

NOTE = {n: i for i, n in enumerate("C C# D D# E F F# G G# A A# B".split())}


def hz(name, octave):
    return 440.0 * 2 ** ((NOTE[name] + 12 * (octave + 1) - 69) / 12)


# two bars per chord (8 beats ≈ 6.7 s): Fmaj9 – Dm9 – Bbmaj7 – C6/9, a slow warm loop
CHORDS = [
    [("F", 3), ("A", 3), ("C", 4), ("E", 4), ("G", 4)],
    [("D", 3), ("F", 3), ("A", 3), ("C", 4), ("E", 4)],
    [("A#", 2), ("D", 3), ("F", 3), ("A", 3), ("C", 4)],
    [("C", 3), ("E", 3), ("G", 3), ("A", 3), ("D", 4)],
]
BASS = [("F", 2), ("D", 2), ("A#", 1), ("C", 2)]
CHORD_LEN = 8 * BEAT

t_all = np.arange(int(LENGTH * SR)) / SR
left = np.zeros_like(t_all)
right = np.zeros_like(t_all)


def env(n, attack, release, total):
    e = np.ones(n)
    a, r = int(attack * SR), int(release * SR)
    e[:a] = np.linspace(0, 1, a) ** 2
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** 1.5
    return e


def add(sig, start, pan=0.0, gain=1.0):
    i = int(start * SR)
    j = min(len(t_all), i + len(sig))
    if i >= len(t_all):
        return
    s = sig[: j - i] * gain
    left[i:j] += s * np.cos((pan + 1) * np.pi / 4)
    right[i:j] += s * np.sin((pan + 1) * np.pi / 4)


def pad(freq, dur):
    t = np.arange(int(dur * SR)) / SR
    s = np.zeros_like(t)
    for cents, amp in ((-4, 0.5), (0, 0.8), (5, 0.5)):
        f = freq * 2 ** (cents / 1200)
        s += amp * (np.sin(2 * np.pi * f * t) + 0.18 * np.sin(2 * np.pi * 2 * f * t))
    s *= 1 + 0.06 * np.sin(2 * np.pi * 0.17 * t + rng.uniform(0, 6))
    return s * env(len(t), 1.8, 2.2, dur)


def pluck(freq, dur=3.2):
    t = np.arange(int(dur * SR)) / SR
    s = (np.sin(2 * np.pi * freq * t) + 0.42 * np.sin(2 * np.pi * 2 * freq * t) * np.exp(-t * 2.2)
         + 0.16 * np.sin(2 * np.pi * 3 * freq * t) * np.exp(-t * 3.5) + 0.06 * np.sin(2 * np.pi * 4.01 * freq * t) * np.exp(-t * 5))
    return s * np.exp(-t * 1.25) * env(len(t), 0.006, 0.4, dur)


def bass(freq, dur):
    t = np.arange(int(dur * SR)) / SR
    return (np.sin(2 * np.pi * freq * t) + 0.12 * np.sin(2 * np.pi * 2 * freq * t)) * np.exp(-t * 0.35) * env(len(t), 0.05, 1.0, dur)


PIANO_FROM, PIANO_TO = 13.0, 77.0   # arpeggios while the product is on screen
END = 75.7                          # the last chord, as the wordmark lands (src/timeline.ts: brand at 2250f, wordmark settles ≈ +21f)

k = 0
start = 0.0
while start < END:
    chord, root = CHORDS[k % 4], BASS[k % 4]
    dur = min(CHORD_LEN, END - start) + 2.4
    for name, octv in chord:
        add(pad(hz(name, octv), dur), start, pan=rng.uniform(-0.35, 0.35), gain=0.055)
    if start >= 6.0:
        add(bass(hz(*root), dur), start, gain=0.16)
    if PIANO_FROM <= start + CHORD_LEN and start < PIANO_TO:
        order = [0, 2, 4, 3, 1, 3, 2, 4]   # gentle up-and-around pattern, one note per beat
        for b in range(8):
            at = start + b * BEAT
            if at < PIANO_FROM or at > PIANO_TO:
                continue
            name, octv = chord[order[b]]
            add(pluck(hz(name, octv + 1)), at, pan=(-0.4 if b % 2 else 0.4), gain=0.10 * (0.85 if b % 2 else 1.0))
    start += CHORD_LEN
    k += 1

# the ending: one bright chord that rings out
for name, octv in [("F", 2), ("F", 3), ("C", 4), ("E", 4), ("A", 4), ("G", 5)]:
    add(pluck(hz(name, octv), 8.0), END, pan=rng.uniform(-0.3, 0.3), gain=0.11)
    add(pad(hz(name, octv), LENGTH - END), END, gain=0.045)

# room: convolution with a soft decaying-noise tail (stereo-decorrelated), mixed in lightly
ir_len = int(2.6 * SR)
ir_t = np.arange(ir_len) / SR
mix = []
for ch, seed in ((left, 1), (right, 2)):
    noise = np.random.default_rng(seed).standard_normal(ir_len) * np.exp(-ir_t * 2.4)
    noise[: int(0.012 * SR)] = 0
    n = len(ch) + ir_len
    size = 1 << (n - 1).bit_length()
    wet = np.fft.irfft(np.fft.rfft(ch, size) * np.fft.rfft(noise, size), size)[: len(ch)]
    wet /= np.max(np.abs(wet)) + 1e-9
    dry = ch / (np.max(np.abs(ch)) + 1e-9)
    mix.append(0.72 * dry + 0.30 * wet)
stereo = np.stack(mix, axis=1)
fade = np.ones(len(t_all))
fade[: int(2.0 * SR)] = np.linspace(0, 1, int(2.0 * SR)) ** 2
fade[-int(4.0 * SR):] *= np.linspace(1, 0, int(4.0 * SR)) ** 1.6
stereo *= fade[:, None]
stereo *= 0.62 / np.max(np.abs(stereo))   # peak about -4 dBFS
pcm = (stereo * 32767).astype("<i2")
with wave.open(sys.argv[1] if len(sys.argv) > 1 else "public/music.wav", "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
print("music", round(LENGTH, 1), "s")
