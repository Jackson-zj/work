from pathlib import Path

import pytest
from openpyxl import Workbook


def save_workbook_with_csv_suffix(path: Path, rows: list[list[object]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def test_loads_normalized_unique_asins_from_excel_content(tmp_path):
    from app.tail_takeover import load_tail_takeover_asins

    path = tmp_path / "takeover.csv"
    save_workbook_with_csv_suffix(path, [
        ["ASIN", "国家"],
        [" b001 ", "US"],
        ["B002", "DE"],
        ["b001", "UK"],
        [None, "US"],
    ])

    assert load_tail_takeover_asins(path) == frozenset({"B001", "B002"})


def test_missing_takeover_file_is_rejected(tmp_path):
    from app.tail_takeover import TailTakeoverFileError, load_tail_takeover_asins

    path = tmp_path / "missing.csv"

    with pytest.raises(TailTakeoverFileError, match="missing.csv"):
        load_tail_takeover_asins(path)


def test_non_workbook_takeover_file_is_rejected(tmp_path):
    from app.tail_takeover import TailTakeoverFileError, load_tail_takeover_asins

    path = tmp_path / "takeover.csv"
    path.write_bytes(b"ASIN\nB001\n")

    with pytest.raises(TailTakeoverFileError, match="takeover.csv"):
        load_tail_takeover_asins(path)


def test_takeover_workbook_requires_asin_header(tmp_path):
    from app.tail_takeover import TailTakeoverFileError, load_tail_takeover_asins

    path = tmp_path / "takeover.csv"
    save_workbook_with_csv_suffix(path, [["SKU", "国家"], ["SKU-1", "US"]])

    with pytest.raises(TailTakeoverFileError, match="ASIN"):
        load_tail_takeover_asins(path)
