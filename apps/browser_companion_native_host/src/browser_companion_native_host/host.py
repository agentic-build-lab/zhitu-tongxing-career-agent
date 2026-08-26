from __future__ import annotations

import os
from pathlib import Path
import sys

from .action_store import BrowserActionStore
from .processor import NativeMessageProcessor
from .protocol import NativeMessagingProtocolError, read_message, write_message


def _enable_binary_stdio() -> None:
    if os.name != "nt":
        return
    import msvcrt

    msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)


def main() -> int:
    _enable_binary_stdio()
    database_value = os.environ.get("BROWSER_COMPANION_DATABASE", "").strip()
    store = BrowserActionStore(Path(database_value) if database_value else None)
    processor = NativeMessageProcessor(store)
    input_stream = sys.stdin.buffer
    output_stream = sys.stdout.buffer

    while True:
        try:
            message = read_message(input_stream)
            if message is None:
                return 0
            response = processor.handle(message)
        except NativeMessagingProtocolError as exc:
            response = {
                "ok": False,
                "liveSendEnabled": False,
                "actions": [],
                "error": str(exc)[:300],
            }
            write_message(output_stream, response)
            return 1
        except ValueError as exc:
            response = {
                "ok": False,
                "liveSendEnabled": False,
                "actions": [],
                "error": str(exc)[:300],
            }
        write_message(output_stream, response)


if __name__ == "__main__":
    raise SystemExit(main())
