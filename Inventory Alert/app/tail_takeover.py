from __future__ import annotations

from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook


class TailTakeoverFileError(ValueError):
    """Raised when the tail-takeover product workbook cannot be loaded."""


def load_tail_takeover_asins(path: Path) -> frozenset[str]:
    workbook = None
    try:
        workbook = load_workbook(
            BytesIO(path.read_bytes()),
            read_only=True,
            data_only=True,
        )
        sheet = workbook[workbook.sheetnames[0]]
        header = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True))
        asin_column = next(
            (
                index
                for index, value in enumerate(header)
                if str(value or "").strip().upper() == "ASIN"
            ),
            None,
        )
        if asin_column is None:
            raise TailTakeoverFileError(
                f"tail takeover file has no ASIN header: {path}"
            )
        return frozenset(
            normalized
            for row in sheet.iter_rows(min_row=2, values_only=True)
            if asin_column < len(row)
            for normalized in (str(row[asin_column] or "").strip().upper(),)
            if normalized
        )
    except TailTakeoverFileError:
        raise
    except Exception as exc:
        raise TailTakeoverFileError(
            f"cannot load tail takeover file: {path}"
        ) from exc
    finally:
        if workbook is not None:
            workbook.close()
