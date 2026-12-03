import json

from realtybot.journal import PostedJournal


def test_missing_file_is_empty_journal(tmp_path):
    journal = PostedJournal(tmp_path / "posted.jsonl")
    assert journal.contains(["oglasi:4003656"]) is False
    assert journal.all() == set()


def test_add_persists_for_new_instance(tmp_path):
    path = tmp_path / "nested" / "dir" / "posted.jsonl"
    journal = PostedJournal(path)
    journal.add(["oglasi:4003656", "4zida:6b022a6e"])

    reopened = PostedJournal(path)
    assert reopened.contains(["4zida:6b022a6e"])
    assert reopened.all() == {"oglasi:4003656", "4zida:6b022a6e"}


def test_repeated_add_does_not_duplicate_lines(tmp_path):
    path = tmp_path / "posted.jsonl"
    journal = PostedJournal(path)
    journal.add(["oglasi:4003656"])
    journal.add(["oglasi:4003656", "oglasi:4003656"])
    journal.add(["oglasi:4003656"])

    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["key"] == "oglasi:4003656"
    assert isinstance(record["ts"], int)


def test_broken_lines_are_skipped(tmp_path):
    path = tmp_path / "posted.jsonl"
    path.write_text(
        "not json\n"
        "\n"
        "{}\n"
        '{"ts": 1}\n'
        '{"key": 42}\n'
        '{"key": "oglasi:4003656", "ts": 1}\n',
        encoding="utf-8",
    )
    journal = PostedJournal(path)
    assert journal.all() == {"oglasi:4003656"}

    # битые строки не мешают дописывать новые ключи
    journal.add(["cityexpert:45837"])
    assert PostedJournal(path).all() == {"oglasi:4003656", "cityexpert:45837"}


def test_contains_true_if_any_key_matches(tmp_path):
    journal = PostedJournal(tmp_path / "posted.jsonl")
    journal.add(["oglasi:4003656"])

    assert journal.contains(["cityexpert:1", "oglasi:4003656"]) is True
    assert journal.contains(["cityexpert:1", "4zida:x"]) is False
    assert journal.contains([]) is False


def test_unicode_key_round_trips(tmp_path):
    path = tmp_path / "posted.jsonl"
    key = "oglasi:Београд-Чукарица"
    journal = PostedJournal(path)
    journal.add([key])

    raw = path.read_text(encoding="utf-8")
    assert "Београд-Чукарица" in raw
    assert json.loads(raw.strip())["key"] == key
    assert PostedJournal(path).all() == {key}


def test_all_returns_copy(tmp_path):
    journal = PostedJournal(tmp_path / "posted.jsonl")
    journal.add(["oglasi:4003656"])

    keys = journal.all()
    keys.add("fake:1")
    assert journal.all() == {"oglasi:4003656"}
