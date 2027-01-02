# AI Access: let another AI edit videos

Any AI that speaks MCP, or can send an HTTP request, can use AI Studio as a full video editor: look at footage, cut it, add B-roll, music, titles and captions, check its own work and export the finished video.

## Connect an AI

**An app on this computer (MCP, no key).** The dashboard does not need to be running.

```powershell
claude mcp add ai-studio -- D:/Editor-Ai-studio-/.venv/Scripts/python.exe D:/Editor-Ai-studio-/scripts/agent_mcp.py
```

Other MCP apps take the same command in their config; add `"--scopes", "read,edit,render"` to the arguments to withhold exporting. The dashboard's **AI Access** tab shows the config with your real paths filled in.

**MCP over HTTP.** Start the dashboard, create a key, then:

```powershell
claude mcp add --transport http ai-studio http://127.0.0.1:8765/mcp --header "Authorization: Bearer studio_..."
```

**REST, for any other AI, script or automation tool.** Every tool is one endpoint. The OpenAPI file at `http://127.0.0.1:8765/agent/v1/openapi.json` can be imported into most agent builders.

```bash
curl -X POST http://127.0.0.1:8765/agent/v1/tools/apply_edits -H "Authorization: Bearer studio_..." -H "Content-Type: application/json" \
  -d '{"project_id":"demo","operations":[{"op":"remove_range","start":4,"end":6}]}'
curl -T clip.mp4 http://127.0.0.1:8765/agent/v1/projects/demo/upload/clip.mp4 -H "Authorization: Bearer studio_..."
```

### Few tokens by default

An AI pays for every word it reads, so over MCP it first gets only the 27 everyday tools, about a quarter of the text of the full list. `find_tools("make music")` shows any other tool and `use_tool` runs it; calling one directly by name also works. To list everything from the start, add `--tools all` to `agent_mcp.py`, or `?tools=all` to the `/mcp` address.

Answers are short too: `get_timeline` takes `only`, `start` and `end`, long caption lists and word times come only when asked for, sheets with many frames use smaller frames, and `view_library` shows all material in one picture.

## API keys

Create keys in the **AI Access** tab or with `python scripts/agent_keys.py create "My agent"`. A key is shown once; only its hash is stored, in the git-ignored `config/agent_keys.json`. Keys can be limited to some projects, set to expire, and revoked at any time.

| Scope | Allows |
| :--- | :--- |
| `read` | See projects, footage, timelines and analysis |
| `edit` | Create projects, import media, edit (always undoable) |
| `render` | Render previews |
| `export` | Export final videos |
| `admin` | Open human locks, open bundles, use the trash. Off by default |

**An AI on another computer.** The server listens only on this computer. To let a cloud AI in, point a tunnel you trust at port 8765. Through a tunnel only `/mcp` and `/agent/v1/` answer, and both need a key; the dashboard itself stays local.

## Hours of work in one call

| Tool | What it replaces |
| :--- | :--- |
| `auto_edit` | The whole first cut: removes dead air, fillers, restarts and repeated takes, frames the subject, hides jump cuts, evens exposure, adds captions, title and music, renders a preview |
| `find_mistakes` | Listening through for "um", restarts and retakes |
| `follow_subject` | Keyframing a crop so a wide shot works in a vertical frame |
| `sync_sound` | Lining up a separate microphone recording by ear |
| `beat_montage` | Choosing the liveliest moments and cutting them on the beat |
| `cut_words` | Editing by text: read the script with `get_script`, delete words, and the picture and sound go with them |
| `multicam_edit` | Lining up cameras by sound and cutting to whoever is speaking |
| `match_color` | Making shots from different cameras look alike |
| `make_version` | Rebuilding an edit as a Short, a square post or a wide video |
| `apply_style` | Giving the whole edit one look: colour, camera moves, transitions, captions, music and sound effects, in 12 styles. `none` takes it off again |
| `sync_to_beat` | Nudging cuts onto the music's beats, and pulses, flashes or shakes on them |
| `make_shorts` | Finding passages that stand alone and turning the chosen ones into reframed, captioned Shorts |
| `track_object` | Keyframing by hand: pins a title or picture to something that moves, or covers a face or number plate |

Each result is made of ordinary edits, so the AI can inspect, adjust or undo it. Pauses where something happens on screen are kept and reported, never cut for silence alone.

## Directing: references, plans and self-review

| Tool | What it does |
| :--- | :--- |
| `study_reference` | Measures how a finished video you like is edited: cuts per minute and how that changes, punch-ins, how often a new picture comes, colours, caption place and size, music, tempo, hits on cuts. Saved under a name for every project |
| `match_reference` | Puts that style on your film in one undo step: colours, punch-ins at sentence starts, captions, newly composed music, sound hits. It lists what it leaves to the AI, such as where a picture is missing |
| `plan_video` | How an experienced editor lays out 11 kinds of videos: Tamil vlog, Tamil comedy, Tamil story, mass intro, explainer, tech review, food, top list, podcast clip, Short, cinematic travel |
| `review_edit` | Judges the cut against a kind of video or a learned style: opening, still stretches, pace, music, captions, ending, each with a time and a remedy. `check_edit` looks for faults, this looks for boredom |
| `make_visualizer` | Bars, a wave or a ring that moves with a voice or music |
| `add_progress_bar`, `import_captions` | The bar that fills as the film runs; captions from an SRT or WebVTT file |

A reference must be a video file you add to the project; nothing is downloaded from YouTube. Only numbers are kept, in the git-ignored `assets/reference_styles/`. Use it to learn a craft, not to copy someone's pictures, words or music.

For Tamil: caption looks `tamil` and `tamil_boxed`, styles `mass` and `troll`, and the music mood `kuthu`.

## Making what is not in the footage

Everything here is made on this computer, without AI models or downloads, and is free to use.

| Tool | What it makes |
| :--- | :--- |
| `make_music` | Background music in 12 moods, composed to the exact length with a real ending. Returns its beats and sections |
| `make_sound` | 38 sound effects: whoosh, riser, impact, pop, typing, rain, record scratch, airhorn, crickets, sad trombone and more |
| `make_graphic` | 16 animated graphics: charts, counters, countdowns, checklists, chats, typed code, lower thirds, quotes, confetti, snow |
| `split_screen` | 2 to 9 shots at once in 10 layouts |
| `pop_words` | Key words shown large at the moment they are spoken |
| `make_title` | 14 lettering styles (gradient, neon, chrome, gold, fire, 3D, comic, meme...) with each letter moving, in any language including Tamil |
| `make_background` | 17 moving backgrounds: gradients, aurora, liquid, synthwave, fire, bokeh, or your own shader |
| `add_shape`, `make_voiceover` | Shapes, and narration in a Windows voice |
| `make_thumbnail`, `export_gif` | A graded still with large words, and a short GIF |

## Writing code

When no tool fits, the AI writes one.

| Tool | What it does |
| :--- | :--- |
| `make_animation` | Films any HTML, CSS, SVG, canvas or WebGL the AI writes, see-through where nothing is drawn. `test` shows frames and code errors and changes nothing |
| `code_effect` | Runs the AI's GLSL over a clip, or one of 12 presets: hologram, underwater, comic ink, disintegrate, shockwave... |
| `save_template`, `list_templates` | Keeps good code in `assets/agent_templates/` for other projects, and shows worked examples |

The code is treated as hostile. It runs in the sandbox of the installed Chrome or Edge, in a throw-away profile, with no network (this computer included), no files and no access to the dashboard. A page that hangs is stopped. Code over footage runs after everything else, so it cannot uncover something blurred.

## Finding things online

| Tool | What it does |
| :--- | :--- |
| `suggest_visuals` | Lists where the same shot stays up with nothing over it, with the words spoken there |
| `gather_media` | Takes a list of needs (clips, pictures, music, sounds, memes), then searches, downloads and places them all in one call, and returns one picture sheet |
| `find_media` | Searches blank meme templates (by name or feeling), pictures, music, sounds and clips, and returns a picture sheet to choose from |
| `grab_media` | Downloads a result, or the best match for a query, and places it |
| `make_meme` | Writes on a template or any picture and places it |
| `get_credits` | The credit lines to publish, and what nobody has cleared |

Sources: Imgflip (templates), Openverse, Wikimedia Commons, NASA, two curated film collections of the Internet Archive, and Pixabay when its key is in `.env`. A clip that is longer than needed starts at its liveliest moment, which skips title cards. Pictures, clips, music and sounds are limited to licences that allow changes and commercial use. **Meme templates are different: they are popular pictures whose owners have not given permission.** They are marked as not cleared, `check_edit` repeats it, and you decide. Search words leave this computer, so the AI is told never to put private details in them.

## Editing a photo, clip or sound itself

`edit_media` runs a list of steps over anything in the project, filmed, made or found, and returns a new item with a before/after picture. The original is kept, and its source and licence carry over. `replace` puts the result in place of the original on the timeline.

| For | Steps |
| :--- | :--- |
| Pictures | cut out the subject, sticker outline, shadow, new background, erase something small, round corners, border, paste others on top |
| Pictures and clips | crop, extend to a new shape, resize, rotate, flip, automatic repair, colour, 12 looks, blur or pixelate (all or a box), sharpen, denoise, grain, vignette |
| Clips | trim, cut, speed, reverse, boomerang, stabilise, mute, take a frame as a picture, take the sound |
| Sounds, and the sound of clips | trim, cut, speed, pitch, loudness, noise, speech clean-up, bass and treble, echo, telephone, reverse, loop, shorten silences |

## Jokes

`add_gag` plays 26 classic jokes with picture, timing and sound in one undoable step: freeze frame, dramatic zoom, replay, rewind, "a few moments later", crickets, sunglasses, emoji burst, achievement and more. `suggest_gags` finds openings in the script, and `bleep_words` censors speech and captions.

GIF, moving WebP and SVG files can be imported; they become see-through films or pictures.

## What the AI can do

| Job | Tools and operations |
| :--- | :--- |
| See and hear | `view_media_frames`, `analyze_media` (pauses, shot changes, loudness, beats), `transcribe_media`, `set_transcript` |
| Cut | `add_clip`, `split_clip`, `trim_clip`, `move_clip`, `remove_range`, `remove_source_ranges`, `suggest_pause_cuts` |
| Picture | speed, slow motion, reverse, freeze frames, stabilising, crop / fit / blurred background, animated zoom, 58 transitions, colour grade and LUTs, colour wheels, curves, skin and hue isolation, 35 creative effects (`add_fx`), regions hidden by blur, pixels or black that stay on what they hide in every shape, and small still marks erased |
| Precise trims | `roll_edit`, `slip_clip`, `slide_clip`, `split_edit` (J and L cuts), `rate_stretch`, `overwrite`, `speed_ramp`, `close_gaps`, `push_items`, `duplicate` |
| Layers | adjustment layers (`add_adjustment`: colour and effects across cuts), `copy_look` to paste attributes, B-roll, picture-in-picture, logos, green screen, shapes, masks, 23 blend modes, corner pin, crop, keyframes, motion presets, titles by letter, word or line |
| Sound | voice clean-up, looping music that dips under speech, sound effects, voice-over (recorded, or spoken by Windows), volume keyframes, EQ, compression, pitch, bus faders, room tone, loudness target |
| Captions | word-by-word highlight in 10 looks, built from the transcript to match the current cut, plus `.srt` on export |
| Check | `render_preview`, `view_timeline_frames`, `view_scopes`, `find_moments`, `compare_revisions`, `check_edit` (with story notes) |
| Keep promises | `lock` a track or a time range, `dry_run`, markers for setups and payoffs |
| Manage media | bins, tags, licences, `search_media`, `make_proxies`, `relink_media`, `nest_project` |
| Deliver | `export_video` at full size from the original media: H.264, H.265, AV1, VP9, ProRes, DNxHR; `export_audio`; `export_project` for Premiere/Resolve XML, EDL, OpenTimelineIO, stems, captions, chapters; `export_bundle` |
| Recover | `undo`, `redo`, `list_revisions`, `restore_revision` |

`get_editing_guide` teaches the AI the working method, and `describe_operations` gives exact parameters.

To watch the results yourself, open the **AI Access** tab: **AI edits** lists every project an AI has edited and plays its previews and exports.

## The Studio tab

The **Studio** tab is a timeline editor for the same projects. You and an AI see one timeline, one history and the same rules, and an AI's edits appear while you watch.

- Left: footage, script, things to create (learning from a video, styles, music, sounds, graphics, online search, jokes, titles, backgrounds, Shorts, thumbnails, shapes, voice-over), history. Centre: player and source monitor. Right: settings for the selection, scopes, checks.
- Keys: `Space` play, `J K L`, arrows step, `S` split, `Q` / `W` trim to the playhead, `V R Y U` select, roll, slip, slide, `Delete` ripple, `Shift+Delete` leave a gap, `M` marker, `T` title, `N` snap, `I` / `O` in the source monitor, `+ - \` zoom, `Ctrl+Z`, `A` adjustment layer, `Ctrl+C` / `Ctrl+V` copy and paste, `Ctrl+Shift+V` paste only the look, `Ctrl+D` duplicate. `?` shows them all.
- `Ctrl+K` finds any command, effect, transition, sound or style by name. Right-click the timeline for what fits there. `Shift`-click selects several things to move, delete or give one look.
- Drag files from your computer onto the timeline or the footage list.
- **Check** has two buttons: whether the cut is boring, and whether anything is broken.
- **Lock** on a track also stops AIs: only you can open a lock you made.

## How it works

```
AI --MCP stdio-- scripts/agent_mcp.py --+
AI --MCP HTTP--- /mcp ------------------+-- service.py (tools, revisions) -- document.py (edit rules)
AI --REST------- /agent/v1/ ------------+                                 \- render.py, media.py (FFmpeg)
```

- The edit lives in `projects/<id>/agent_edit/`, one file per revision. It is separate from the dashboard's approved timeline, which an AI can copy (`import_dashboard_timeline`) but never change.
- Footage locked in the dashboard stays locked here.
- Rendering caches each clip in `cache/agent_segments/` (10 GB cap), so a small change re-renders only what it touched. Clips are prepared side by side, and previews are put together from stretches of about 8 seconds that are kept too. Exports are always made in one pass.
- Exports go to `output/<project>/`. Original media is only ever read.

## Limits

- `auto_edit` makes a clean first cut. It does not judge the story; the connected AI or a person still has to.
- Removing fillers and retakes, and captions, need a transcript. Fillers and retakes also need word times.
- `follow_subject` tracks movement and skin tones because no face model is installed. Check the frames; `set_focus_track` corrects it.
- FFmpeg must be installed. Previews and CPU exports work without a GPU.
- `transcribe_media` needs a Whisper model under `models/`. Without one, the AI supplies the transcript through `set_transcript`.
- Remotion templates are not available to AIs yet; titles and captions are drawn by FFmpeg.
- Edits sent to other programs carry cuts, speeds, levels, dissolves and markers, not grades, titles or effects; the tool lists what was left behind. The XML has been checked for structure but not opened in Premiere or Resolve. AAF is not supported.
- Not available, because they need AI models that are not installed: dubbing, lip-sync, removing the background of a moving clip without a green screen, tracking masks, and searching pictures by description. Lottie files, pixel sorting and colour management beyond Rec. 709 are also missing.
- `make_music` is simple electronic music built from rules, not a recording or an AI composition.
- `make_graphic` draws Latin, Greek and Cyrillic letters only. For Tamil and other scripts use titles (`add_text`).
- `track_object` matches appearance. It reports where it lost the object; before relying on it to hide a person, watch the whole range.
- Coded animations need Chrome or Edge. A title takes a few seconds and a full-screen ten-second animation about a minute, and a shader on a long clip slows its export.
- `remove_background` on a picture works by colour and outline, not by understanding it. It needs one whole subject with a box round it; hair and busy backgrounds come out rough.
- Found media is matched by its title. `gather_media` says when a title does not mention what was asked for; the AI should look at it.
- Online libraries sometimes refuse or time out; `find_media` says which. Licences are as the libraries state them, so check anything important. Pexels can be searched but not downloaded from.
- `study_reference` measures; it does not understand a video. It looks at the first 15 minutes, can miss very soft cuts, and finds captions only when they are bright, outlined and centred. Humour, framing and graphics are for the connected AI to see in the sheet it returns.
- Nirmala UI, which ships with Windows, draws the Tamil captions. Elsewhere another Tamil font must be installed.
- `suggest_gags` matches words and pauses. It does not understand humour; the connected AI has to.

## Tests

```powershell
.venv\Scripts\python.exe scripts\agent_studio\test_document.py
.venv\Scripts\python.exe scripts\agent_studio\test_render.py
.venv\Scripts\python.exe scripts\agent_studio\test_api.py
.venv\Scripts\python.exe scripts\agent_studio\test_smart.py
.venv\Scripts\python.exe scripts\agent_studio\test_pro.py
.venv\Scripts\python.exe scripts\agent_studio\test_finish.py
.venv\Scripts\python.exe scripts\agent_studio\test_fx.py
.venv\Scripts\python.exe scripts\agent_studio\test_make.py
.venv\Scripts\python.exe scripts\agent_studio\test_code.py
.venv\Scripts\python.exe scripts\agent_studio\test_edit.py
.venv\Scripts\python.exe scripts\agent_studio\test_ref.py
```

They generate their own media, so they run on a clean clone.

## Thanks

The Studio tab's layout and the list of creative effects were guided by [FreeCut](https://github.com/walterlow/freecut) and [OpenCut](https://github.com/OpenCut-app/opencut-classic) (both MIT). No code was copied from them.
