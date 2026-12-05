from __future__ import annotations

import os
import signal

from bacpack import device_process


def test_device_ignores_ctrl_c(monkeypatch):
    calls = []
    monkeypatch.setattr(signal, "signal", lambda sig, handler: calls.append((sig, handler)))
    monkeypatch.setattr(os, "dup2", lambda *a: None)
    monkeypatch.delenv("BACPACK_SERVICE", raising=False)
    device_process.prepare_device_process()
    assert (signal.SIGINT, signal.SIG_IGN) in calls


def test_device_keeps_its_console_outside_a_service(monkeypatch):
    dups = []
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(os, "dup2", lambda src, dst: dups.append((src, dst)))
    monkeypatch.delenv("BACPACK_SERVICE", raising=False)
    device_process.prepare_device_process()
    assert dups == []


def test_device_releases_inherited_stdio_under_a_service(monkeypatch):
    """Each of stdin, stdout and stderr is replaced by the null device, and
    the descriptor opened for it is closed again."""
    dups, opened, closed = [], [], []
    devnull_fd = 9999
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(os, "open", lambda path, flags, *a: opened.append(path) or devnull_fd)
    monkeypatch.setattr(os, "dup2", lambda src, dst: dups.append((src, dst)))
    monkeypatch.setattr(os, "close", closed.append)
    monkeypatch.setenv("BACPACK_SERVICE", "1")
    device_process.prepare_device_process()
    assert opened == [os.devnull]
    assert sorted(dups) == [(devnull_fd, 0), (devnull_fd, 1), (devnull_fd, 2)]
    assert closed == [devnull_fd]
