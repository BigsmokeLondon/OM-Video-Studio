# Changelog

All notable changes to O.M. Video Studio. Newest first. Downloads for every version are on the [releases page](https://github.com/BigsmokeLondon/OM-Video-Studio/releases).

## 1.24.1 - 2026-12-09

- **Re-wrap container** now offers `.ts` (MPEG transport stream) two ways: **ts (copy, no quality loss)** for a seconds-fast copy, and **ts (re-encode to H.264 + AAC, max compatibility)** for sources `.ts` does not take well, such as VP9 or AV1 video or Opus sound from a webm or mkv.
- **Convert video format** also lists `ts` (H.264 + AAC).

## 1.24.0 - 2026-12-02

**New tool: Timeline AV Studio** (Combine), a multi-track video, audio and effects editor. Add clips, drag to arrange, then export one video.

- **The editor**: a multi-track video and audio editor. Several video and audio tracks, film strips and waveforms, drag to move, drag the ends to trim, split at the red line (S), snap, undo/redo, save/open projects (.omtl). Per clip: volume, own-sound on/off, fade in/out, position and size (picture-in-picture). Preview follows the red line; Play, or Play with sound (10 s); Export mixes everything with one ffmpeg run. Choose a platform size (TikTok, Instagram, YouTube...) from the Picture list; output names carry the size or effect. **Save audio** (original and MP3 320k) and **Save video only** per clip, an **Open output folder** button, a favourites star, and a sound when a save or export finishes.
- **Delete + close gap** (button, right-click, Shift+Delete) removes a clip and slides the later clips on its tracks left. **Autosave**: the timeline is saved to the app's data folder a few seconds after every change, and offered back the next time you open Timeline AV Studio if the app closed before you saved.
- **Speed and reverse**: every video or audio clip has a Speed box (0.1x to 8x: 0.5 = slow motion, 2 = double speed; sound keeps its pitch) and a Play backwards tick. The clip gets shorter or longer on the timeline, and trimming and splitting still work. Playing backwards holds the clip in memory while exporting, so keep reversed clips short.
- **Text**: a Text tab with six styles (Title, Lower third, Caption, Big shout, Top banner, Plain text). Double-click or drag one onto an Effects track, type your words in the side panel, pick a colour, size and fade, and click the picture to place the text. Long lines shrink to fit.
- **Transitions**: a Transitions tab with Crossfade, Slide from left/right/top/bottom, Zoom in, Dip to black, Dip to white and Flash. Double-click or drag one onto the Effects track; it clicks onto the nearest cut (a slide, fade or zoom starts at the next clip and holds the clip before it on its last picture; dips and flashes centre on the cut). Stretch its ends for a longer or shorter transition.
- **Effects**: a left-hand Effects tab (next to Media) shows every Looks, Colour, Stylise and Fix-ups effect as a card with a live thumbnail. Double-click a card or drag it onto an orange **Effects track**; drag its ends to stretch it over the part you want, move it, stack effects on more tracks, change Strength / Extra / Colour in the side panel. Shown in the preview when paused and applied on Export. **Zoom** cards (Slow zoom in / Slow zoom out) zoom smoothly across the length of the clip, so stretching the clip makes the zoom slower; click the picture to choose the spot it zooms to. **My looks**: drop `.cube` / `.3dl` colour looks (free LUT packs) into the Effects folder (Open folder button) and they appear as cards too.

## 1.23.0 - 2026-11-28

**Blur is now a full tool.** Seven kinds of blur (Box, Smooth, Pixelate, Frosted glass, Motion left-right, Motion up-down, Black out), with soft edges. Blur the whole picture as before, or draw rectangles, circles or freehand shapes on the video and blur just those, or everything outside them. A film strip along the bottom sets where each shape starts and ends, and Play preview shows the result in a pop-out window. The old Blur settings give the same result as before. **Four new tools in Effects & Colour, with 45 effects:** Looks (VHS, old film, glitch, film grain, CRT scan lines, camera shake, teal and orange, vintage, neon, noir, strobe, dreamy glow), Colour grading (warmth, tint, vibrance, exposure, shadows, highlights, curves, hue, keep one colour, auto white balance and levels), Stylise (cartoon, sketch, emboss, posterize, painting, edge glow, RGB split, mirror, threshold, thermal) and Fix-ups (banding, flicker, lens distortion, dark video, colour cast, haze, soft skin, and a logo remover where you draw several boxes, each for its own seconds). Every effect has Before and After pictures and a film strip to choose where it applies. 77 tools in total.

## 1.22.0 - 2026-11-27

**New tool: Zoom & Pan.** Zoom in and out and move across a video at different speeds, anywhere along its length. A timeline under the picture has a Zoom lane and a Pan lane: scrub to a moment, turn the mouse wheel on the picture to zoom and drag to move the gold box, and a marker appears. Slide markers to change when things happen, and pick one to set its speed (Smooth, Steady, Slow start, Slow end or Jump) or type its exact value. The picture and the result follow the slider at once, and **Play preview** opens a separate window that plays the move (a rough copy, no sound; the saved video is full quality and keeps its sound). The output can stay the original size or be reframed, for example vertical for TikTok. 73 tools in total.

## 1.21.0 - 2026-11-27

**Trim can keep several sections.** In Trim / cut, press "Keep another section" to mark more parts of the same video; they show as blue bands on the film strip, click one to edit it, and "Remove this section" drops the one you are editing. When you run it the kept sections are cut out and joined in time order (overlapping ones are merged). You can also type them in "More sections to keep", like 1:00-1:30; 2:00-2:20. Several sections are always re-encoded. The film strip sits along the bottom of the window and shows kept parts in green and cut parts in red. A section list under it (click a row to edit that section), **Invert** (mark what to throw away, then swap), **Undo / Redo** (Ctrl+Z / Ctrl+Y), keyboard shortcuts (Space play/pause, I / O set start / end, N new section, arrows nudge a frame, Shift = 1 s) and **Preview all kept sections** (plays the joined result with sound).

## 1.20.0 - 2026-11-19

**New tool: Face Blur (photo).** The same face finder and covers as Face Blur, for single pictures (JPG, PNG, WebP, BMP, TIFF). Cover faces with a circle or square in blur, pixelate, black or an emoji, add covers by hand by pressing and dragging on the After picture, and choose all faces, all except the ones you pick, or only the ones you pick. The result is saved next to the original in the same format. Phone photos that are turned (EXIF) come out the right way up. As with video, no detector finds every face, so check the result; black is the safest cover. 72 tools in total.

**About window:** the buttons now sit on two rows so none are cut off.

## 1.19.0 - 2026-11-19

**New tool: Face Blur.** Finds faces in a video and covers them with a circle or square that follows each face. Cover with blur, pixelate, solid black or an emoji (40 bundled). Adjust size, strength, sensitivity and how long a cover stays after a face is lost. The editor shows a preview of the covers on the chosen frame. Add extra covers by hand for faces it misses (press and drag on the After picture to place and size them, with optional start and end times), and choose to cover all faces, all except faces you pick, or only the faces you pick. Face finding uses a small bundled OpenCV model, so it works offline on Windows and Mac. No detector finds every face, so check the result; black is the safest cover. The installer is larger because OpenCV is now included. 71 tools in total.

**Also in this release (1.18.2):** clearer Trim and Trim audio descriptions, and a fix so "Normal size" works again after "Fill screen".

## 1.18.2 - 2026-11-18

**Clearer tool descriptions.** The descriptions of Trim, Crop and Trim audio (About window and the illustrated guide) now mention Fill screen, the draggable crop box, audio zoom, the length label and the green play marker with Pause. Guide screenshots refreshed.

## 1.18.1 - 2026-11-18

**Contact form has its own inbox.** Messages from the About window now go to a Formspree form that belongs to O.M. Video Studio.

## 1.18.0 - 2026-11-17

**Contact form in the About window.** Found a bug or want a new tool? Open About, fill in your name, email (so I can reply) and message, answer the small spam-check sum and press **Send message**; **Copy message** copies it instead if you prefer to email. Messages are delivered by Formspree and arrive labelled with the app name and version.

## 1.17.1 - 2026-11-17

**Trim audio, much bigger and easier.** Press Fill screen and the waveform moves under the tool and stretches across the whole window. Zoom into the waveform with the mouse wheel (or + / -), move along it with Shift + wheel or the arrow keys, and press Whole file (or 0) to see everything again; the selection always stays in view. The selection box now shows its **Length**. While you play the selection, a green marker with the time moves across the waveform; **Pause** leaves the marker where the sound stopped so you can drag a yellow edge onto it (it snaps) or press **Start here** / **End here**, then **Resume** to carry on. The length label and play marker also work in Trim and the other film-strip tools.

## 1.17.0 - 2026-11-17

**Drag the crop box on the live picture.** In Crop, grab the box with the mouse to move it, drag a square to resize it, or use the mouse wheel to make it bigger or smaller; the number boxes and sliders stay in step, and "Keep the shape" locks the proportions. **Fill screen** button (also F11) and drag-to-resize on every tool window with a live preview. **Tool windows no longer lock the main window**, so you can open several tools side by side. **Fix:** Run did nothing when the saved output folder was on a drive that is no longer connected; that folder is now ignored and a clear message is shown if a folder cannot be used.

## 1.16.0 - 2026-11-13

**A new look.** Rounded tool cards with an icon and a one-line description, a search box for all 70 tools, a slimmer header, and a sidebar that shows how many tools each group has. The input area now shows a thumbnail of your file with its length, size and codec, and where the result will be saved. A new **Settings** window (the gear in the header) holds the theme, language, text size, the graphics card switch and Check graphics card button, the sounds, and the option to show ffmpeg commands. The log is tucked away behind **Show details** and opens by itself if a job fails. Buttons are now **Choose files** and **Whole folder**.

## 1.15.0 - 2026-11-07

**Uses your graphics card automatically.** NVIDIA, AMD, Intel and Apple hardware encoders are detected at start-up and used when found, with an automatic fall back to the CPU. A **Check GPU** button shows what was found and a **Use GPU** box turns it off. **New look:** the company is now O.M. Industries Inc, with a new logo in the header and a colour splash screen. **About button:** lists every tool with a description, and opens the [illustrated guide](docs/ABOUT.md) with a screenshot of every tool.

## 1.14.0 - 2026-11-01

**Clip timeline for Join clips and Join with crossfade.** Every clip shows as a block in order, with its first frame, name and length. Drag a block to change the order, and see the total length (with the crossfade overlaps taken off). The previews now show the first clip and the one that follows it, even when the Input box is empty.

## 1.13.0 - 2026-11-01

**Bigger, scrubbable previews everywhere.** Every window with a preview can now be stretched (the pictures grow with it), and the Before/After and Crop previews have a **Preview at** slider, so you can check an effect at any moment in the video.

## 1.12.0 - 2026-11-01

**Film strip with draggable handles in more tools.** Trim audio (a waveform), Make a GIF, Speed ramp and Add a title now have the same timeline as Trim: drag the two handles to choose the part, and the boxes and sliders follow. Play selection plays just that part.

## 1.11.0 - 2026-11-01

**Play a sample before you run.** Effects, resize/crop/rotate, speed, title and timer, and audio operations (volume, loudness, tempo, pitch, denoise, equaliser, fades, music and narration) now have a **Play sample** button. It makes a few seconds with your exact settings and plays it with sound, so you can check the result before running the whole job.

## 1.10.0 - 2026-11-01

**Play your Trim before you cut.** A new **Play selection** button plays just the part between your Start and End handles, with sound, in its own player window (and a Stop button). The time labels on the film strip are now much larger and easier to read.

## 1.9.0 - 2026-11-01

**Smoother Trim.** Dragging a Start or End handle now shows the picture instantly (from a small frame cache built in the background when you open Trim), and the sharp exact frame follows when you let go.

## 1.8.0 - 2026-11-01

**Trim now has a film strip.** A row of thumbnails across the whole video, with a time ruler and two draggable gold handles for Start and End (the parts being cut out are dimmed). The preview is larger and shows the frame at whichever handle you moved last, and the Trim window can be stretched to get a bigger view. The Start and End boxes, sliders and nudge buttons stay in step with the handles.

## 1.7.0 - 2026-10-20

**macOS version (experimental).** Download `OM-Video-Studio-macOS-arm64.zip` (Apple Silicon: M1 and newer) or `OM-Video-Studio-macOS-intel.zip` (Intel Macs) from the release page. See *Install on a Mac* below. The Windows app is unchanged.

## 1.6.2 - 2026-10-20

Pressing a tool with no input file or folder chosen now plays the Windows alert sound, explains what to do, and puts the cursor in the Input box. (Join, Crossfade and Slideshow still let you list clips inside their own window.)

## 1.6.1 - 2026-10-20

**Full file report** now saves a readable `full report <file name>.txt` (summary first, then the complete ffprobe data) in the output folder and opens it in Notepad.

## 1.6.0 - 2026-10-19

- **13 languages.** Pick one from the drop-down at the top right: Urdu, Bengali, Nepali, Arabic, Russian, Hindi, Punjabi, Spanish, French, German, Portuguese, Italian and Turkish (plus English). The app offers to restart to switch. Menus, buttons, operation names and option labels are translated; longer help sentences and some messages stay in English. Arabic and Urdu text is shown correctly, but the window layout is not mirrored right-to-left.
- **Completion sounds.** A short two-note ping when a job finishes, a different, longer rising chime when a batch or queue finishes, and a low falling tone if everything failed. Tick or untick **Sound** in the bottom bar to turn them on or off.

## 1.5.0 - 2026-10-19

**Resize** now has a size dropdown from 144p / 240p / 320p up to 4K and 8K (with a "never enlarge" tick box), sliders for custom sizes, and a before/after preview that also shows the old and new pixel size.

## 1.4.0 - 2026-10-19

- **Sliders everywhere they make sense.** Trim, Trim audio, Thumbnail, GIF, Freeze frame, Split, Fades, Crop (width, height and position), Silence removal, text start/end times and more now have sliders under the boxes. Time boxes use a **minutes:seconds:milliseconds** counter (e.g. `001:22:400`), with -1s / -.1s / +.1s / +1s nudge buttons for exact cuts. Typing in the box moves the slider, and the other way round.
- **Live before/after preview for every video and image operation**, not just Trim and Crop. Change an option and the preview frame updates.

## 1.3.0 - 2026-10-19

- **Job queue.** Select several files at once (Browse files… or drop them together), then use **Add to queue** in any operation's window. Line up different operations, reorder them in the **Queue** window and run the lot with one click.
- **Live preview for Trim and Crop.** The window shows the start and end frames of your cut, or the cropped result, and updates as you type.
- **Copy ffmpeg command.** Every operation window has a button that copies the exact ffmpeg command to the clipboard, and **Copy last command** in the bottom bar copies the one just run. Handy for learning ffmpeg or scripting.

## 1.2.0 - 2026-10-19

*Export for social media* under Format & Quality. Pick TikTok, Instagram Reels, YouTube Shorts, YouTube, X or Instagram feed, and the app resizes, re-encodes (H.264 + AAC, fast-start MP4) and fills any spare space with a blurred background, black bars or a crop.
