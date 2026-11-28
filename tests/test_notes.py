import time

from whispr import history


def _store(tmp_path) -> history.History:
    return history.History(tmp_path / "db.sqlite")


def test_note_roundtrip(tmp_path):
    store = _store(tmp_path)
    note_id = store.add_note("Notes from the weekly product sync.", title="Notes from", duration=754)
    notes = store.recent_notes()
    assert len(notes) == 1
    assert notes[0].id == note_id
    assert notes[0].title == "Notes from"
    assert notes[0].text.startswith("Notes from the weekly")
    assert notes[0].duration_label == "12:34"


def test_newest_note_comes_first_and_delete_removes_it(tmp_path):
    store = _store(tmp_path)
    first = store.add_note("first note")
    second = store.add_note("second note")
    assert [note.id for note in store.recent_notes()] == [second, first]
    store.delete_note(second)
    assert [note.id for note in store.recent_notes()] == [first]


def test_notes_are_separate_from_dictation_history(tmp_path):
    store = _store(tmp_path)
    store.add(text="dictated words")
    store.add_note("a longer note")
    assert store.stats()["count"] == 1
    assert len(store.recent_notes()) == 1


def test_streak_counts_consecutive_days_ending_today(tmp_path):
    store = _store(tmp_path)
    now = time.time()
    for offset in (0, 86400, 2 * 86400):
        store._conn.execute(
            "INSERT INTO transcripts (created_at, text) VALUES (?, ?)",
            (now - offset, f"day {offset}"),
        )
    store._conn.commit()
    assert store.streak() == 3
