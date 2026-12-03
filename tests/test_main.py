"""Starting the app a second time."""
import sys

from owae import __main__ as m


def _run_second_launch(pipe, monkeypatch, found: bool) -> list:
    opened = []
    monkeypatch.setattr(sys, "argv", ["owae", "--config", str(pipe.tmp / "config.yaml")])
    monkeypatch.setattr(m, "_port_busy", lambda host, port: True)          # the first copy is running
    monkeypatch.setattr(m, "_focus_existing", lambda title: found)
    monkeypatch.setattr(m, "_window", lambda url, on_close: opened.append(url))
    m.main()
    return opened


def test_second_launch_brings_the_open_window_forward(pipe, monkeypatch):
    assert _run_second_launch(pipe, monkeypatch, found=True) == []          # no extra window


def test_second_launch_opens_a_window_when_none_is_open(pipe, monkeypatch):
    assert _run_second_launch(pipe, monkeypatch, found=False) == ["http://127.0.0.1:8765"]
