import json
import sys
from typing import Any, cast

from monoview._monoview import show_url as _show_native
from monoview._runner import INTERRUPT_EXIT_CODE


def _parse_size_pair(value: Any) -> tuple[int | None, int | None] | None:  # noqa: ANN401
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2:  # noqa: PLR2004
        msg = f"invalid size constraint payload: {value!r}"
        raise ValueError(msg)
    return (cast("int | None", value[0]), cast("int | None", value[1]))


def _load_payload() -> dict[str, Any]:
    raw = sys.stdin.read()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        msg = "worker payload must be a JSON object"
        raise TypeError(msg)
    return payload


def main() -> int:
    try:
        payload = _load_payload()
        _show_native(
            payload["url"],
            title=payload["title"],
            width=payload["width"],
            height=payload["height"],
            min_size=_parse_size_pair(payload.get("min_size")),
            max_size=_parse_size_pair(payload.get("max_size")),
            download_dir=payload.get("download_dir"),
            download_conflict=payload["download_conflict"],
            data_dir=payload.get("data_dir"),
            external_links=payload["external_links"],
        )
    except KeyboardInterrupt:
        return INTERRUPT_EXIT_CODE
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{exc}\n")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
