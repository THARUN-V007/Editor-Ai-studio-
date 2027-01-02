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

| `apply_style` | Giving the whole edit one look: colour, camera moves, transitions, captions, music and sound effects, in 10 styles. `none` takes it off again |
| `sync_to_beat` | Nudging cuts onto the music's beats, and pulses, flashes or shakes on them |
| `make_shorts` | Finding passages that stand alone and turning the chosen ones into reframed, captioned Shorts |
| `track_object` | Keyframing by hand: pins a title or picture to something that moves, or covers a face or number plate |

Each result is made of ordinary edits, so the AI can inspect, adjust or undo it. Pauses where something happens on screen are kept and reported, never cut for silence alone.

## Making what is not in the footage

Everything here is made on this computer, without AI models or downloads, and is free to use.

| Tool | What it makes |
| :--- | :--- |
| `make_music` | Background music in 12 moods, composed to the exact length with a real ending. Returns its beats and sections |
| `make_sound` | 26 sound effects: whoosh, riser, impact, pop, ding, typing, rain and more |
| `make_graphic` | 16 animated graphics: charts, counters, countdowns, checklists, chats, typed code, lower thirds, quotes, confetti, snow |
| `split_screen` | 2 to 9 shots at once in 10 layouts |
| `pop_words` | Key words shown large at the moment they are spoken |
| `add_shape`, `make_voiceover` | Shapes, and narration in a Windows voice |
| `make_thumbnail`, `export_gif` | A graded still with large words, and a short GIF |

## What the AI can do

| Job | Tools and operations |
| :--- | :--- |
| See and hear | `view_media_frames`, `analyze_media` (pauses, shot changes, loudness, beats), `transcribe_media`, `set_transcript` |
| Cut | `add_clip`, `split_clip`, `trim_clip`, `move_clip`, `remove_range`, `remove_source_ranges`, `suggest_pause_cuts` |
| Picture | speed, slow motion, reverse, freeze frames, stabilising, crop / fit / blurred background, animated zoom, 58 transitions, colour grade and LUTs, colour wheels, curves, skin and hue isolation, 35 creative effects (`add_fx`), regions hidden by blur, pixels or black that stay on what they hide in every shape, and small still marks erased |
| Precise trims | `roll_edit`, `slip_clip`, `slide_clip`, `split_edit` (J and L cuts), `rate_stretch`, `overwrite`, `speed_ramp`, `close_gaps`, `push_items` |
| Layers | B-roll, picture-in-picture, logos, green screen, shapes, masks, 23 blend modes, corner pin, crop, keyframes, motion presets, titles by letter, word or line |
| Sound | voice clean-up, looping music that dips under speech, sound effects, voice-over (recorded, or spoken by Windows), volume keyframes, EQ, compression, pitch, bus faders, room tone, loudness target |
| Captions | word-by-word highlight in 8 looks, built from the transcript to match the current cut, plus `.srt` on export |
| Check | `render_preview`, `view_timeline_frames`, `view_scopes`, `find_moments`, `compare_revisions`, `check_edit` (with story notes) |
| Keep promises | `lock` a track or a time range, `dry_run`, markers for setups and payoffs |
| Manage media | bins, tags, licences, `search_media`, `make_proxies`, `relink_media`, `nest_project` |
| Deliver | `export_video` at full size from the original media: H.264, H.265, AV1, VP9, ProRes, DNxHR; `export_audio`; `export_project` for Premiere/Resolve XML, EDL, OpenTimelineIO, stems, captions, chapters; `export_bundle` |
| Recover | `undo`, `redo`, `list_revisions`, `restore_revision` |

`get_editing_guide` teaches the AI the working method, and `describe_operations` gives exact parameters.

To watch the results yourself, open the **AI Access** tab: **AI edits** lists every project an AI has edited and plays its previews and exports.

## The Studio tab

The **Studio** tab is a timeline editor for the same projects. You and an AI see one timeline, one history and the same rules, and an AI's edits appear while you watch.

- Left: footage, script, things to create (styles, music, sounds, graphics, Shorts, thumbnails, shapes, voice-over), history. Centre: player and source monitor. Right: settings for the selection, scopes, checks.
- Keys: `Space` play, `J K L`, arrows step, `S` split, `Q` / `W` trim to the playhead, `V R Y U` select, roll, slip, slide, `Delete` ripple, `Shift+Delete` leave a gap, `M` marker, `T` title, `N` snap, `I` / `O` in the source monitor, `+ - \` zoom, `Ctrl+Z`.
- **Lock** on a track also stops AIs: only you can open a lock you made.

## How it works

```
AI --MCP stdio-- scripts/agent_mcp.py --+
AI --MCP HTTP--- /mcp ------------------+-- service.py (tools, revisions) -- document.py (edit rules)
AI --REST------- /agent/v1/ ------------+                                 \- render.py, media.py (FFmpeg)
```

- The edit lives in `projects/<id>/agent_edit/`, one file per revision. It is separate from the dashboard's approved timeline, which an AI can copy (`import_dashboard_timeline`) but never change.
- Footage locked in the dashboard stays locked here.
- Rendering caches each clip in `cache/agent_segments/` (10 GB cap), so a small change re-renders only what it touched.
- Exports go to `output/<project>/`. Original media is only ever read.

## Limits

- `auto_edit` makes a clean first cut. It does not judge the story; the connected AI or a person still has to.
- Removing fillers and retakes, and captions, need a transcript. Fillers and retakes also need word times.
- `follow_subject` tracks movement and skin tones because no face model is installed. Check the frames; `set_focus_track` corrects it.
- FFmpeg must be installed. Previews and CPU exports work without a GPU.
- `transcribe_media` needs a Whisper model under `models/`. Without one, the AI supplies the transcript through `set_transcript`.
- Remotion templates are not available to AIs yet; titles and captions are drawn by FFmpeg.
- Edits sent to other programs carry cuts, speeds, levels, dissolves and markers, not grades, titles or effects; the tool lists what was left behind. The XML has been checked for structure but not opened in Premiere or Resolve. AAF is not supported.
- Not available, because they need AI models that are not installed: dubbing, lip-sync, removing a background without a green screen, tracking masks, and searching pictures by description. Lottie files, pixel sorting and colour management beyond Rec. 709 are also missing.
- `make_music` is simple electronic music built from rules, not a recording or an AI composition.
- `make_graphic` draws Latin, Greek and Cyrillic letters only. For Tamil and other scripts use titles (`add_text`).
- `track_object` matches appearance. It reports where it lost the object; before relying on it to hide a person, watch the whole range.
- Stock search returns media whose licence still has to be checked by a person.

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
```

They generate their own media, so they run on a clean clone.

## Thanks

The Studio tab's layout and the list of creative effects were guided by [FreeCut](https://github.com/walterlow/freecut) and [OpenCut](https://github.com/OpenCut-app/opencut-classic) (both MIT). No code was copied from them.
