"""Telegram polling errors: network blips are warnings, real faults are errors.

Errors at ERROR level are forwarded to the owner as a DM, so only faults that
need the owner's attention may be logged that high.
"""

from __future__ import annotations

import logging

import pytest
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError, TimedOut

from hamroh.telegram_io.dispatcher import _on_polling_error


@pytest.mark.parametrize(
    "exc",
    [NetworkError("httpx.ReadError: "), TimedOut("Timed out")],
)
def test_network_blip_is_a_warning(
    exc: NetworkError, caplog: pytest.LogCaptureFixture
) -> None:
    """Given a dropped connection while polling, the owner gets no DM."""
    # When the updater reports the blip.
    with caplog.at_level(logging.DEBUG, logger="hamroh.telegram_io"):
        _on_polling_error(exc)

    # Then it is logged as a warning, never as an error.
    levels = [r.levelno for r in caplog.records]
    assert levels == [logging.WARNING], f"expected one warning, got {levels}"


@pytest.mark.parametrize(
    "exc",
    [Conflict("terminated by other getUpdates request"), BadRequest("bad")],
)
def test_real_fault_is_an_error(
    exc: TelegramError, caplog: pytest.LogCaptureFixture
) -> None:
    """Given a polling fault that won't heal, the owner is told."""
    # When the updater reports it.
    with caplog.at_level(logging.DEBUG, logger="hamroh.telegram_io"):
        _on_polling_error(exc)

    # Then it is logged as an error, so it reaches the owner.
    levels = [r.levelno for r in caplog.records]
    assert levels == [logging.ERROR], f"expected one error, got {levels}"
