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
| `admin` | Unlock protected footage. Off by default |

**An AI on another computer.** The server listens only on this computer. To let a cloud AI in, point a tunnel you trust at port 8765. Through a tunnel only `/mcp` and `/agent/v1/` answer, and both need a key; the dashboard itself stays local.

## Hours of work in one call

| Tool | What it replaces |
| :--- | :--- |
| `auto_edit` | The whole first cut: removes dead air, fillers, restarts and repeated takes, frames the subject, hides jump cuts, evens exposure, adds captions, title and music, renders a preview |
| `find_mistakes` | Listening through for "um", restarts and retakes |
| `follow_subject` | Keyframing a crop so a wide shot works in a vertical frame |
| `sync_sound` | Lining up a separate microphone recording by ear |
| `beat_montage` | Choosing the liveliest moments and cutting them on the beat |
| `make_version` | Rebuilding an edit as a Short, a square post or a wide video |

Each result is made of ordinary edits, so the AI can inspect, adjust or undo it. Pauses where something happens on screen are kept and reported, never cut for silence alone.

## What the AI can do

| Job | Tools and operations |
| :--- | :--- |
| See and hear | `view_media_frames`, `analyze_media` (pauses, shot changes, loudness, beats), `transcribe_media`, `set_transcript` |
| Cut | `add_clip`, `split_clip`, `trim_clip`, `move_clip`, `remove_range`, `remove_source_ranges`, `suggest_pause_cuts` |
| Picture | speed, slow motion, reverse, freeze frames, stabilising, crop / fit / blurred background, animated zoom, 20 transitions, colour grade and LUTs, effects, blurred regions that stay on what they hide in every shape |
| Layers | B-roll, picture-in-picture, logos, green screen, titles with animation |
| Sound | voice clean-up, looping music that dips under speech, sound effects, voice-over, loudness to -14 LUFS |
| Captions | word-by-word highlight, built from the transcript to match the current cut, plus `.srt` on export |
| Check | `render_preview`, `view_timeline_frames`, `check_edit` |
| Deliver | `export_video` at full size from the original media, H.264 or H.265 |
| Recover | `undo`, `redo`, `list_revisions`, `restore_revision` |

`get_editing_guide` teaches the AI the working method, and `describe_operations` gives exact parameters.

To watch the results yourself, open the **AI Access** tab: **AI edits** lists every project an AI has edited and plays its previews and exports.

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
- Stock search returns media whose licence still has to be checked by a person.

## Tests

```powershell
.venv\Scripts\python.exe scripts\agent_studio\test_document.py
.venv\Scripts\python.exe scripts\agent_studio\test_render.py
.venv\Scripts\python.exe scripts\agent_studio\test_api.py
.venv\Scripts\python.exe scripts\agent_studio\test_smart.py
```

They generate their own media, so they run on a clean clone.
