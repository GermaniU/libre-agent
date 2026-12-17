"""Enteros de entorno inválidos no deben tumbar el import de config."""
import importlib

import config


def test_entero_invalido_no_tumba_el_import(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MAX_TOKENS", "8192 # corto")
    monkeypatch.setenv("DEFAULT_CTX", "treinta y dos mil")
    monkeypatch.setenv("UPLOAD_MAX_MB", "no-numero")
    try:
        importlib.reload(config)
        assert config.TELEGRAM_MAX_TOKENS == 8192
        assert config.DEFAULT_CTX == 32768
        assert config.UPLOAD_MAX_BYTES == 20 * 1024 * 1024
    finally:
        monkeypatch.delenv("TELEGRAM_MAX_TOKENS")
        monkeypatch.delenv("DEFAULT_CTX")
        monkeypatch.delenv("UPLOAD_MAX_MB")
        importlib.reload(config)


def test_entero_valido_se_respeta(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MAX_TOKENS", "4096")
    try:
        importlib.reload(config)
        assert config.TELEGRAM_MAX_TOKENS == 4096
    finally:
        monkeypatch.delenv("TELEGRAM_MAX_TOKENS")
        importlib.reload(config)
