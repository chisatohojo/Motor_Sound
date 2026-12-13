"""Offline statistics and bounded piano-roll queries."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import accumulate

from .library import peak_polyphony
from .player import Capability, Window


GM = """Acoustic Grand Piano|Bright Acoustic Piano|Electric Grand Piano|Honky-tonk Piano|Electric Piano 1|Electric Piano 2|Harpsichord|Clavinet
Celesta|Glockenspiel|Music Box|Vibraphone|Marimba|Xylophone|Tubular Bells|Dulcimer
Drawbar Organ|Percussive Organ|Rock Organ|Church Organ|Reed Organ|Accordion|Harmonica|Tango Accordion
Nylon Guitar|Steel Guitar|Jazz Guitar|Clean Guitar|Muted Guitar|Overdriven Guitar|Distortion Guitar|Guitar Harmonics
Acoustic Bass|Fingered Bass|Picked Bass|Fretless Bass|Slap Bass 1|Slap Bass 2|Synth Bass 1|Synth Bass 2
Violin|Viola|Cello|Contrabass|Tremolo Strings|Pizzicato Strings|Orchestral Harp|Timpani
String Ensemble 1|String Ensemble 2|Synth Strings 1|Synth Strings 2|Choir Aahs|Voice Oohs|Synth Voice|Orchestra Hit
Trumpet|Trombone|Tuba|Muted Trumpet|French Horn|Brass Section|Synth Brass 1|Synth Brass 2
Soprano Sax|Alto Sax|Tenor Sax|Baritone Sax|Oboe|English Horn|Bassoon|Clarinet
Piccolo|Flute|Recorder|Pan Flute|Blown Bottle|Shakuhachi|Whistle|Ocarina
Square Lead|Sawtooth Lead|Calliope Lead|Chiff Lead|Charang Lead|Voice Lead|Fifths Lead|Bass and Lead
New Age Pad|Warm Pad|Polysynth Pad|Choir Pad|Bowed Pad|Metallic Pad|Halo Pad|Sweep Pad
Rain|Soundtrack|Crystal|Atmosphere|Brightness|Goblins|Echoes|Sci-Fi
Sitar|Banjo|Shamisen|Koto|Kalimba|Bagpipe|Fiddle|Shanai
Tinkle Bell|Agogo|Steel Drums|Woodblock|Taiko Drum|Melodic Tom|Synth Drum|Reverse Cymbal
Guitar Fret Noise|Breath Noise|Seashore|Bird Tweet|Telephone Ring|Helicopter|Applause|Gunshot""".replace("\n", "|").split("|")


def summarize(song, arrangement, rate):
    window = Window(arrangement, song.duration_us, 0, rate, Capability(channels=4))
    used_ms = defaultdict(int)
    for event in window.events:
        used_ms[event.tone.motor] += event.duration_ms
    tracks = defaultdict(list)
    for note in song.notes:
        tracks[note.track].append(note)
    by_track = defaultdict(set)
    for tone in arrangement.tones:
        by_track[tone.source.track].add(tone.motor)
    outcomes = arrangement.outcomes or {}
    rows = []
    for index, name in enumerate(song.tracks, 1):
        notes = tracks[index]
        pitches = [note.number for note in notes]
        rows.append((index, name, ", ".join(map(str, sorted({n.channel for n in notes}))),
                     ", ".join(sorted({"打楽器" if n.percussion else GM[n.program] for n in notes})),
                     f"{min(pitches)}–{max(pitches)}" if pitches else "—", len(notes),
                     round(sum(pitches) / len(pitches), 1) if pitches else "",
                     ", ".join(map(str, sorted(by_track[index]))),
                     sum(outcomes.get(n.id) in ("adopted", "folded") for n in notes),
                     sum(outcomes.get(n.id) == "reduced" for n in notes),
                     sum(outcomes.get(n.id) in ("range", "filtered") for n in notes)))
    return (window, peak_polyphony((e.at_ms, e.at_ms + e.duration_ms) for e in window.events),
            dict(used_ms), rows)


class Timeline:
    def __init__(self, items, end):
        self.items = tuple(items)
        self.starts = tuple(item.start_us for item in self.items)
        self.ends = tuple(accumulate((end(item) for item in self.items), max))

    def visible(self, start, end, limit=160):
        lo = bisect_right(self.ends, start)
        hi = bisect_left(self.starts, end)
        stride = max(1, (hi - lo + limit - 1) // limit)
        return self.items[lo:hi:stride]
