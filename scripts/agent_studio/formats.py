"""Kinds of videos people make, as an experienced editor would plan them: parts, pace, sound, and the tools that do it."""

from __future__ import annotations

from typing import Any

# change_every: the longest a viewer should look at the same thing, in seconds. Parts are shares of the film or fixed seconds.
FORMATS: dict[str, dict[str, Any]] = {
    "tamil_vlog": {"about": "Tamil day-in-the-life or travel vlog", "change_every": 5, "style": "vlog", "captions": "tamil", "music": ["happy", "lofi"], "parts": [
        "0-8s: the funniest or most beautiful moment first, no greeting, hard cut", "8-12s: title with make_title, one whoosh", "Vanakkam and today's plan in under 15s", "each place: wide shot, detail, face reaction, in that order; speed_ramp for travel", "one honest quiet moment without music", "last 10s: what comes next, subscribe as a joke, not a plea"],
        "do": "Jump cuts tightened with cut_words; punch_in on reactions; captions for the key lines; real place sounds under the music.", "avoid": "the same transition at every cut; music louder than the voice"},
    "tamil_comedy": {"about": "Tamil comedy, troll and reaction channel", "change_every": 2.5, "style": "troll", "captions": "tamil", "music": ["happy", "kuthu"], "parts": [
        "0-3s: the most absurd line or face, frozen with add_gag freeze", "setup in one or two sentences", "then a beat of: statement, pause, punch-in, meme or reaction, back", "every third joke bigger than the last two", "callback to the first joke at the end"],
        "do": "suggest_gags for openings; gather_media kind meme; bleep_words; short dead silence before the punchline (silence is the joke).", "avoid": "a meme on every line; mocking someone's looks, caste, religion or language; clips of films you have no rights to"},
    "tamil_story": {"about": "narrated true story, history, crime or mystery in Tamil", "change_every": 4, "style": "documentary", "captions": "tamil", "music": ["tense", "cinematic"], "parts": [
        "0-10s: the unanswered question, over the strongest picture", "title on black, boom", "who, where, when, with a map or date made by make_graphic or make_title", "rising facts, each with its own picture; change the music at the turn", "the answer after a full second of silence", "what it means for the viewer"],
        "do": "suggest_visuals longest=4, then gather_media for all of it; slow push on every still; riser into each turn.", "avoid": "pictures that claim to show the event when they do not: label them as illustration"},
    "mass_intro": {"about": "hero entry in the manner of South Indian mass films", "change_every": 1.5, "style": "mass", "captions": None, "music": ["kuthu", "epic"], "parts": [
        "3-5s: others look, feet, hands, back of the head; never the face", "silence for half a second", "the face, in slow motion, on the music's first hit, with flash and shake", "walk towards the camera at 0.4x between quick 1x details", "name card with make_title style gold or fire, boom", "freeze on the signature pose"],
        "do": "make_music mood kuthu, sync_to_beat hit=shake, speed_ramp, freeze frames, add_adjustment for the teal-orange look.", "avoid": "showing the face early"},
    "explainer": {"about": "teaching or explaining something", "change_every": 4, "style": "clean", "captions": "boxed", "music": ["corporate", "lofi"], "parts": [
        "0-5s: the problem the viewer has, in their words", "the promise: what they can do afterwards", "three to five steps, each with a number on screen and something to see", "the most common mistake", "recap in one picture"],
        "do": "make_graphic for every number and list, at the word that says it; pop_words for the term to remember; zoom into screens.", "avoid": "decoration that shows nothing"},
    "tech_review": {"about": "phone, gadget or app review", "change_every": 3.5, "style": "neon", "captions": "tamil", "music": ["synthwave", "hiphop"], "parts": [
        "0-5s: the verdict or the biggest surprise", "beauty shots on the beat with the price", "three things that are good, each proven on camera", "two that are bad, as honestly", "who should buy it, and who should not", "score card with make_graphic"],
        "do": "split_screen for comparisons; callouts pinned with track_object; whoosh only on section changes.", "avoid": "reading the specification list aloud"},
    "food": {"about": "recipe or street food", "change_every": 2.5, "style": "playful", "captions": "tamil", "music": ["happy", "upbeat"], "parts": [
        "0-3s: the finished dish, the bite, the sound", "ingredients in one overhead shot with names", "steps: hand, pan, close-up, each under 3s", "the pour or the cut in slow motion", "first taste, full reaction, no music"],
        "do": "keep and raise the sizzle; color saturation up a little, never the skin; amounts as text.", "avoid": "covering cooking sounds with music"},
    "top_list": {"about": "top five or top ten", "change_every": 3, "style": "hype", "captions": "impact", "music": ["hiphop", "upbeat"], "parts": [
        "0-5s: tease number one without naming it", "count down, each with the same number card and sound", "one reason and one picture per item", "a surprise in the middle", "number one gets twice the time"],
        "do": "make one number card and reuse it with copy_look; gather_media once for all items.", "avoid": "starting with number one"},
    "podcast_clip": {"about": "a strong passage from a talk or interview", "change_every": 6, "style": "clean", "captions": "tamil", "music": ["ambient"], "parts": [
        "0-3s: the line that makes people stop, even if it came later", "the question, shortened", "the answer without detours", "end on the last strong word, no outro"],
        "do": "multicam_edit or punch-ins on a new thought; make_visualizer when there is no picture; a progress bar.", "avoid": "cutting out what changes the speaker's meaning"},
    "short": {"about": "any vertical Short or Reel under a minute", "change_every": 2, "style": "hype", "captions": "tamil", "music": ["hiphop", "happy"], "parts": [
        "0-1s: movement and words at once", "one idea only", "a new picture, size or word every two seconds", "end so that it runs into its own beginning"],
        "do": "1080x1920, subject framed with follow_subject, captions at y 0.7, clear of the app's buttons.", "avoid": "a greeting, a logo, a slow fade-in"},
    "cinematic_travel": {"about": "places and mood, little or no talking", "change_every": 4, "style": "cinematic", "captions": None, "music": ["cinematic", "calm"], "parts": [
        "one detail in close-up, its real sound", "wide reveal on the first chord", "shots that move the same way follow each other", "people and hands between landscapes", "slower and wider until the last shot holds"],
        "do": "beat_montage, match_color to the best shot, room tone, bars from apply_style cinematic.", "avoid": "drone shot after drone shot"},
}
