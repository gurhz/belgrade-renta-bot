"""Бот без токена: send() печатает в stdout, логику команд можно проверить офлайн."""
from realtybot.bot import Bot
from realtybot.storage import Store, connect


def make_bot(tmp_path, admin: int = 123) -> Bot:
    bot = Bot(Store(connect(tmp_path / "bot.sqlite3")))
    bot.token = ""
    bot.admin = admin
    return bot


def update(text: str, user: int = 123, chat: int = 1) -> dict:
    return {"message": {"text": text, "chat": {"id": chat}, "from": {"id": user}}}


def test_set_price_updates_filters(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle(update("/set_price 450"))

    assert bot.store.get_filters().price_max == 450.0
    assert "450" in capsys.readouterr().out


def test_set_price_rejects_garbage(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle(update("/set_price дорого"))

    assert bot.store.get_filters().price_max == 500.0
    assert "Формат" in capsys.readouterr().out


def test_stop_and_start_toggle_flag(tmp_path):
    bot = make_bot(tmp_path)
    bot.handle(update("/stop"))
    assert bot.store.get_flag("parsing", "on") == "off"

    bot.handle(update("/start"))
    assert bot.store.get_flag("parsing", "on") == "on"


def test_districts_are_saved(tmp_path):
    bot = make_bot(tmp_path)
    bot.handle(update("/set_district Врачар, Звездара"))

    assert bot.store.get_filters().districts == ["Врачар", "Звездара"]


def test_stranger_is_rejected(tmp_path, capsys):
    bot = make_bot(tmp_path, admin=123)
    bot.handle(update("/status", user=999))

    assert "приватный" in capsys.readouterr().out


def test_empty_and_unknown_commands_do_not_crash(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle({"message": {"chat": {"id": 1}, "from": {"id": 123}}})
    bot.handle(update("/чтото"))
    assert "Неизвестная" in capsys.readouterr().out


def test_run_message_uses_posts_limit(tmp_path, monkeypatch, capsys):
    import realtybot.bot as bot_module

    bot = make_bot(tmp_path)
    monkeypatch.setattr(bot_module, "cycle_running", lambda: False)

    started = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None):
            self.target = target
            self.args = args
            self.daemon = daemon

        def start(self):
            started.append(self)

    monkeypatch.setattr(bot_module.threading, "Thread", FakeThread)

    bot.handle(update("/run 1"))

    assert "до 1" in capsys.readouterr().out
    assert started and started[0].args[1] == 1
    assert started[0].args[0] == bot_module.settings.max_scan_per_site


def test_run_rejects_when_cycle_is_running(tmp_path, monkeypatch, capsys):
    import realtybot.bot as bot_module

    bot = make_bot(tmp_path)
    monkeypatch.setattr(bot_module, "cycle_running", lambda: True)

    bot.handle(update("/run"))

    assert "уже идёт" in capsys.readouterr().out


def test_help_lists_commands(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle(update("/help"))

    output = capsys.readouterr().out
    assert "/run" in output
    assert "/set_price" in output
    assert "/post_off" in output
    assert "/llm_off" in output


def test_rhythm_commands(tmp_path, capsys):
    bot = make_bot(tmp_path)

    bot.handle(update("/set_interval 15"))
    assert bot.store.get_flag("interval_min") == "15"

    bot.handle(update("/set_posts 3"))
    assert bot.store.get_flag("max_posts") == "3"

    bot.handle(update("/set_ttl 48"))
    assert bot.store.get_flag("queue_ttl_h") == "48"

    bot.handle(update("/set_posts 999"))
    assert bot.store.get_flag("max_posts") == "3"
    assert "Формат" in capsys.readouterr().out


def test_stats_commands_toggle_flag(tmp_path, capsys):
    bot = make_bot(tmp_path)

    bot.handle(update("/stats_off"))
    assert bot.store.get_flag("stats", "on") == "off"
    assert "не отправляется" in capsys.readouterr().out

    bot.handle(update("/stats_on"))
    assert bot.store.get_flag("stats", "on") == "on"
    assert "будет уходить" in capsys.readouterr().out


def test_docs_command_sends_plain_guide(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle(update("/docs"))

    output = capsys.readouterr().out
    assert "ЧТО ДЕЛАЕТ БОТ" in output
    assert "**" not in output
    assert "|" not in output


def test_docs_chunks_fit_telegram_limit(tmp_path):
    bot = make_bot(tmp_path)
    chunks = bot._chunks(bot._docs_text())

    assert chunks
    assert all(len(chunk) <= 3500 for chunk in chunks)


def test_help_lists_stats_commands(tmp_path, capsys):
    bot = make_bot(tmp_path)
    bot.handle(update("/help"))
    assert "/stats_on" in capsys.readouterr().out


def test_llm_commands_toggle_flag(tmp_path, capsys):
    bot = make_bot(tmp_path)

    bot.handle(update("/llm_off"))
    assert bot.store.get_flag("llm", "on") == "off"
    assert "выключен" in capsys.readouterr().out

    bot.handle(update("/llm_on"))
    assert bot.store.get_flag("llm", "on") == "on"
    assert "включены" in capsys.readouterr().out


def test_extract_stats_from_cli_output():
    from realtybot.bot import Bot

    output = 'INFO pipeline: ok\n{\n  "new_properties": 2,\n  "posted": 2\n}\nновых объектов: 2\n'
    stats = Bot._extract_stats(output)

    assert stats["new_properties"] == 2
    assert stats["posted"] == 2


def test_extract_stats_handles_garbage():
    from realtybot.bot import Bot

    assert Bot._extract_stats("") is None
    assert Bot._extract_stats("без json") is None


