# Colour to Sound (Android)

Point the camera at something; colours become notes, brightness becomes volume.
A native Kotlin port of `colour_to_sound.py` (same mapping, same four play styles, same Scriabin key colours).

## Get the APK

**Easiest – GitHub builds it for you**
1. Create a new GitHub repository and push this folder to it (`main` branch).
2. Open the repo's **Actions** tab, run **Build APK** (it also runs on every push).
3. When it finishes, download the `colour-to-sound-apk` artifact, unzip, and copy `app-debug.apk` to your phone.
4. Open it on the phone and allow "install from this source" when asked.

**Or in Android Studio** – open this folder, let it sync, press Run (phone with USB debugging), or
Build > Build APK(s). Output: `app/build/outputs/apk/debug/app-debug.apk`.

Needs Android 7.0 (API 24) or newer.

## Settings (streamlined from ~28 sliders to 12 controls)

| Group | Control | Notes |
|---|---|---|
| Sound | Volume | |
| | Play style | Hybrid / Hold / Trigger / Majority pluck |
| | Note length | greyed out in Hold |
| | Trigger sensitivity | greyed out in Hold |
| Pitch | Scale | 5 scales |
| | Key follows the main colour | Scriabin tuning on/off (off = hue spread) |
| | Octave shift | -3..+3 |
| Picture | Light sensitivity | |
| | Detail | Coarse / Medium (6x8, the original) / Fine / Very fine |
| | Show note grid | |
| Camera | Auto white balance & brightness | **on by default** |
| | Brightness adjust | nudges the camera's auto-exposure |

Removed from the UI and fixed at the script's defaults: root note, attack/release/glide, gate, gamma,
key hold, retrigger gap, majority share, sustain bed, drone ceiling, brightness mode, software gain,
camera driver sliders, separate mirror/flip (the front camera is mirrored automatically, rotation is handled for you).

## Auto white balance / brightness

Camera auto-exposure and auto-white-balance are on by default, so the picture adapts to the room.
Turn the switch off to freeze both at their current values (what the Python script did by default),
which keeps a given real-world colour on the same note; after a restart it waits ~1.5 s for the exposure to settle before freezing.

## Checking the sound engine

`app/src/main/java/com/colourtosound/Engine.kt` has no Android imports. `tools/DspCheck.kt` renders the script's
built-in demo with it so it can be compared against `python colour_to_sound.py render --demo`:

    kotlinc app/src/main/java/com/colourtosound/Engine.kt tools/DspCheck.kt -include-runtime -d dspcheck.jar
    java -jar dspcheck.jar 0      # 0 hybrid, 1 hold, 2 trigger, 3 majority -> demo_kt_N.f32 (float32 stereo)
