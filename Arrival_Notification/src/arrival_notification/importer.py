from pathlib import Path

from openpyxl import load_workbook


def read_initial_order_codes(path: Path) -> list[str]:
    sheet = load_workbook(path, read_only=True, data_only=True).active
    codes: list[str] = []
    for row in sheet.iter_rows(min_row=2, max_col=2, values_only=True):
        raw = row[1]
        if raw is not None and str(raw).strip():
            codes.append(str(raw).strip())
    return list(dict.fromkeys(codes))
