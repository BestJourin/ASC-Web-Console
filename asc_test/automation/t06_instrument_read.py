"""Bounded transport recovery for read-only instrument snapshots."""

import logging
import time


INSTRUMENT_READ_ATTEMPTS = 6


class InstrumentReadError(ConnectionError):
    """A read-only snapshot failed on every fresh connection."""


def retry_instrument_read(read_once, *, operation, on_retry=None):
    """Retry only reads; read_once must own and close a fresh connection.

    Never pass a settings/output write here. Invalid identities, changed settings
    and filesystem errors must remain visible instead of being retried.
    """
    for attempt in range(INSTRUMENT_READ_ATTEMPTS):
        try:
            return read_once()
        except (ConnectionError, TimeoutError, EOFError) as error:
            detail = str(error) or type(error).__name__
            if attempt + 1 == INSTRUMENT_READ_ATTEMPTS:
                raise InstrumentReadError(
                    f"{operation} failed after {INSTRUMENT_READ_ATTEMPTS} fresh connections: {detail}"
                ) from error
            if on_retry is not None:
                on_retry(operation=operation, attempt=attempt + 2,
                         maxAttempts=INSTRUMENT_READ_ATTEMPTS, detail=detail)
            logging.warning("T06 %s: %s; fresh connection %d/%d",
                            operation, detail, attempt + 2, INSTRUMENT_READ_ATTEMPTS)
            time.sleep(min(0.25 * (attempt + 1), 1.0))
