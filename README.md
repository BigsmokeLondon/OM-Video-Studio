# O.M. Video Studio

![O.M. Video Studio demo](docs/images/demo.gif)

Free point-and-click video, audio and image tools for Windows, powered by ffmpeg. Pick a file, press a button. No commands to learn.
Trim, join, split, convert, compress, extract audio, subtitles, effects, GIFs, thumbnails, one-click social-media export and more (78 operations).

## Screenshots

| Pick a tool | One-click social export | Finished |
|---|---|---|
| [![Main window](docs/images/main-window.png)](docs/images/main-window.png) | [![Social export](docs/images/social-export.png)](docs/images/social-export.png) | [![Finished run](docs/images/finished-run.png)](docs/images/finished-run.png) |

**New in 1.24.1:** **Re-wrap container** and **Convert video format** now offer `.ts` (MPEG transport stream). Re-wrap has two entries: a lossless fast copy, and a full re-encode to H.264 + AAC for sources such as VP9 or AV1 that `.ts` does not take well.

**New in 1.24.0:** **New tool: Timeline AV Studio** (Combine). A multi-track video, audio and effects editor: add clips to video and audio tracks, drag to move, drag the ends to trim, split at the red line, snap, undo and redo, fades, volume, and picture-in-picture. A left-hand **Effects** tab holds **Transitions** (crossfade, slides, zoom in, dips, flash), **Text** (title, lower third, caption and more, typed in the side panel and placed by clicking the picture), slow **Zoom** in and out to a spot you choose, and all the Looks, Colour, Stylise and Fix-up effects as cards you drop on an Effects track and stretch. Per-clip **Speed** (0.1x to 8x) and **Play backwards**, **Delete + close gap**, **Save audio** (original and MP3 320k) and **Save video only**, platform sizes (TikTok, Instagram, YouTube...), your own colour looks (.cube files) in a **My looks** folder, and **autosave** that offers your timeline back if the app closed unexpectedly. 78 tools in total.

**New in 1.23.0:** **Blur is now a full tool.** Seven kinds of blur (Box, Smooth, Pixelate, Frosted glass, Motion left-right, Motion up-down, Black out), with soft edges. Blur the whole picture as before, or draw rectangles, circles or freehand shapes on the video and blur just those, or everything outside them. A film strip along the bottom sets where each shape starts and ends, and Play preview shows the result in a pop-out window. The old Blur settings give the same result as before. **Four new tools in Effects & Colour, with 45 effects:** Looks (VHS, old film, glitch, film grain, CRT scan lines, camera shake, teal and orange, vintage, neon, noir, strobe, dreamy glow), Colour grading (warmth, tint, vibrance, exposure, shadows, highlights, curves, hue, keep one colour, auto white balance and levels), Stylise (cartoon, sketch, emboss, posterize, painting, edge glow, RGB split, mirror, threshold, thermal) and Fix-ups (banding, flicker, lens distortion, dark video, colour cast, haze, soft skin, and a logo remover where you draw several boxes, each for its own seconds). Every effect has Before and After pictures and a film strip to choose where it applies. 77 tools in total.

**New in 1.22.0:** **New tool: Zoom & Pan.** Zoom in and out and move across a video at different speeds. Scrub a timeline, use the mouse wheel to zoom and drag to pan, and set each move to Smooth, Steady, Slow start, Slow end or Jump. Press Play preview to watch the move in a pop-out window. Reframe the output (for example vertical) if you like. 73 tools.

**New in 1.21.0:** **Trim keeps several sections.** Mark more than one part of a video on the film strip and they are cut out and joined in order.

**New in 1.20.0:** **Face Blur (photo).** Cover faces in a photo with a circle or square: blur, pixelate, black or an emoji. Add covers by hand for missed faces, or pick which faces to cover. 72 tools.

**New in 1.19.0:** **Face Blur.** A new tool that finds faces and covers them with a circle or square that follows them: blur, pixelate, black or an emoji. Preview in the editor, add extra covers by hand for missed faces, or pick which faces to cover. Also: clearer Trim descriptions and a fix for "Normal size" after "Fill screen". 71 tools.

**New in 1.18.2:** **Clearer tool descriptions.** The descriptions of Trim, Crop and Trim audio (About window and the illustrated guide) now mention Fill screen, the draggable crop box, audio zoom, the length label and the green play marker with Pause. Guide screenshots refreshed.

**New in 1.18.0:** **Contact form in the About window.** Found a bug or want a new tool? Open About, fill in your name, email (so I can reply) and message, answer the small spam-check sum and press **Send message**; **Copy message** copies it instead if you prefer to email. Messages are delivered by Formspree and arrive labelled with the app name and version.

**New in 1.17.1:** **Trim audio, much bigger and easier.** Press Fill screen and the waveform moves under the tool and stretches across the whole window. Zoom into the waveform with the mouse wheel (or + / -), move along it with Shift + wheel or the arrow keys, and press Whole file (or 0) to see everything again; the selection always stays in view. The selection box now shows its **Length**. While you play the selection, a green marker with the time moves across the waveform; **Pause** leaves the marker where the sound stopped so you can drag a yellow edge onto it (it snaps) or press **Start here** / **End here**, then **Resume** to carry on. The length label and play marker also work in Trim and the other film-strip tools.

**New in 1.17.0:** **Drag the crop box on the live picture.** In Crop, grab the box with the mouse to move it, drag a square to resize it, or use the mouse wheel to make it bigger or smaller; the number boxes and sliders stay in step, and "Keep the shape" locks the proportions. **Fill screen** button (also F11) and drag-to-resize on every tool window with a live preview. **Tool windows no longer lock the main window**, so you can open several tools side by side. **Fix:** Run did nothing when the saved output folder was on a drive that is no longer connected; that folder is now ignored and a clear message is shown if a folder cannot be used.

**New in 1.16.0:** **A new look.** Rounded tool cards with an icon and a one-line description, a search box for all 71 tools, a slimmer header, and a sidebar that shows how many tools each group has. The input area now shows a thumbnail of your file with its length, size and codec, and where the result will be saved. A new **Settings** window (the gear in the header) holds the theme, language, text size, the graphics card switch and Check graphics card button, the sounds, and the option to show ffmpeg commands. The log is tucked away behind **Show details** and opens by itself if a job fails. Buttons are now **Choose files** and **Whole folder**.

Older versions: see the [changelog](CHANGELOG.md).

## Install (Windows 10/11)

1. Go to **[Releases](../../releases/latest)** and download **`OM-Video-Studio-Setup.exe`**.
2. Run it. No admin rights needed, and **you do not need Python**.
   - Windows may show *"Windows protected your PC"* because the app is not code-signed. Click **More info → Run anyway**.
3. Launch **O.M. Video Studio**. If ffmpeg is not on your computer, the app offers to download it for you (about 100 MB, one time).

Prefer no installer? Download `OM-Video-Studio-Portable.zip`, unzip anywhere and run `OM-Video-Studio.exe`.

## Install on a Mac (experimental)

1. Download the right zip from **[Releases](../../releases/latest)**: `OM-Video-Studio-macOS-arm64.zip` for Apple Silicon (M1/M2/M3/M4), `OM-Video-Studio-macOS-intel.zip` for Intel Macs. (Apple menu > About This Mac shows which you have.)
2. Unzip it and drag **OM-Video-Studio** into Applications.
3. The app is not signed with an Apple Developer ID, so the first time macOS will say it cannot be opened. **Right-click (or Control-click) the app > Open > Open.** If it still refuses, run this once in Terminal: `xattr -dr com.apple.quarantine /Applications/OM-Video-Studio.app`
4. ffmpeg is not bundled. If it is missing the app tells you and copies the command: install [Homebrew](https://brew.sh), then run `brew install ffmpeg`, and restart the app.

Test files (two short clips and a photo, copyright-free) are in [docs/test-media](docs/test-media). Testing the Mac version? A step-by-step guide with a tick chart is in [docs/OM_Video_Studio_Mac_Tester_Guide.pdf](docs/OM_Video_Studio_Mac_Tester_Guide.pdf) (also [.docx](docs/OM_Video_Studio_Mac_Tester_Guide.docx)). Developer notes: [script brief](docs/SCRIPT_OVERVIEW.md) and [project overview](docs/PROJECT_OVERVIEW.md).

Mac notes: the GPU checkbox uses Apple VideoToolbox when it works, and Windows-only touches (title-bar colour) are skipped. Please report anything odd - include the log file at `~/Library/Application Support/O.M. Video Studio/om_video_studio_log.txt`.

## Videos

- [Download and install](docs/videos/01-install-mobile.mp4): 49 s, portrait. Getting the installer and first launch.
- [Quick tour](docs/videos/02-quick-tour-mobile.mp4): 66 s, portrait. Pick a file, choose a tool, run it.
- [Full walkthrough](docs/videos/03-full-walkthrough-hd.mp4): about 5 min, 1080p. Every category, with real runs.

More detail in [docs/videos](docs/videos/README.md).

## Notes

- Formerly called *O.M. FFmpeg Studio* (versions 1.0.x). Installing 1.1+ over an old copy upgrades it and keeps your settings.

- Problems are written to `%LOCALAPPDATA%\O.M. Video Studio\om_video_studio_log.txt`. Attach it if you report a bug.
- The app checks GitHub for new releases at start-up and tells you when one is available.
- Uninstall from Windows Settings → Apps.

## Build from source

```
build.bat            # needs Python 3.10-3.13; add Inno Setup to also make the installer
```
Every push to `main` makes GitHub Actions build the installer and publish release `v<VERSION>` (the `VERSION` line in `om_video_studio.py`); bump it to ship a new version.
Run the app straight from source with `pip install -r requirements.txt` then `python om_video_studio.py`.

## Licence

App code: MIT (see `LICENSE`). ffmpeg is a separate project with its own licence; it is downloaded from its official build providers and is not included here.
