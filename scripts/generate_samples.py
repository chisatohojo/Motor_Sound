"""Generate original melodies and MIDI fixtures for Motor_Sound."""

from pathlib import Path

from mido import Message, MetaMessage, MidiFile, MidiTrack


def notes(sequence, step=240, duration=220):
    return [(i * step, note, duration) for i, note in enumerate(sequence)]


def write(output, name, voices, tempos=((0, 500000),)):
    midi = MidiFile(type=1, ticks_per_beat=480)
    conductor = MidiTrack([MetaMessage("track_name", name="Tempo")])
    midi.tracks.append(conductor)
    previous = 0
    for tick, tempo in tempos:
        conductor.append(MetaMessage("set_tempo", tempo=tempo, time=tick - previous))
        previous = tick
    for channel, (title, voice) in enumerate(voices):
        track = MidiTrack([MetaMessage("track_name", name=title),
                           Message("program_change", channel=channel, program=channel)])
        midi.tracks.append(track)
        changes = sorted(change for start, pitch, length in voice
                         for change in ((start, True, pitch), (start + length, False, pitch)))
        previous = 0
        for tick, on, pitch in changes:
            track.append(Message("note_on" if on else "note_off", channel=channel, note=pitch,
                                 velocity=84 if on else 0, time=tick - previous))
            previous = tick
    midi.save(output / f"{name}.mid")


def main():
    output = Path(__file__).resolve().parents[1] / "samples"
    output.mkdir(exist_ok=True)
    scale = [60, 62, 64, 65, 67, 69, 71, 72]
    write(output, "01_scale", [("Scale", notes(scale))])
    write(output, "02_duet", [("Upper", notes([72, 74, 76, 72], 480, 440)),
                              ("Lower", notes([64, 65, 67, 64], 480, 440))])
    write(output, "03_counter_motion", [("Ascending", notes(scale)),
                                        ("Descending", notes(scale[::-1], 260, 230))])
    melody = notes([72, 79, 76, 74, 77, 81, 79, 72, 76, 77, 74, 72], 240, 215)
    bass = notes([60, 65, 67, 64, 65, 60], 480, 420)
    write(output, "04_original", [("Melody", melody), ("Accompaniment", bass)])
    write(output, "05_tempo_changes", [("Scale", notes(scale, 360, 300))],
          [(0, 600000), (840, 380000), (1920, 730000)])
    write(output, "06_octaves", [("Wide register", notes([36, 38, 112, 114, 27, 103, 60, 72]))])
    write(output, "07_polyphony", [("Chords", [(offset * 480, pitch, 400)
                                            for offset, chord in enumerate(((60, 64, 67, 72),
                                                                            (62, 65, 69, 74)))
                                            for pitch in chord])])
    write(output, "08_long_note", [("Long notes", [(0, 69, 6720), (7680, 72, 720)])])


if __name__ == "__main__":
    main()
