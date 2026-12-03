from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from app.models import DataIssue, ProductKey, SalesPlan
from app.normalizer import (
    NormalizationError,
    normalize_asin,
    normalize_decimal,
    normalize_month_header,
)


class SourceReadError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SalesPlanSource:
    dataset_id: str
    country: str
    sheet_name: str
    target_group: str
    year: int
    months: tuple[int, ...] = tuple(range(1, 13))
    required_months: tuple[str, ...] = ()


DEPARTMENT2_SOURCE = SalesPlanSource(
    dataset_id="department2_us",
    country="US",
    sheet_name="总表",
    target_group="目标",
    year=2026,
    months=tuple(range(7, 13)),
)


DEPARTMENT1_SHEETS = (
    ("department1_de", "DE", ("派对DE", "其他DE")),
    ("department1_uk", "UK", ("派对UK", "其他UK")),
)


def merge_source_plans(
    plans: list[SalesPlan],
) -> tuple[list[SalesPlan], list[DataIssue]]:
    grouped: dict[str, list[SalesPlan]] = defaultdict(list)
    for plan in plans:
        grouped[plan.key.asin].append(plan)
    return KingsoftWorkbookReader._collapse_rows(grouped)


class KingsoftWorkbookReader:
    required_headers = ("自定义SKU", "ASIN", "运营", "产品中文名称")

    def load_sales_plan(
        self, path: Path
    ) -> tuple[list[SalesPlan], list[DataIssue]]:
        return self.load_source(path, DEPARTMENT2_SOURCE)

    def load_source(
        self,
        path: Path,
        source: SalesPlanSource,
    ) -> tuple[list[SalesPlan], list[DataIssue]]:
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            raise SourceReadError(
                f"Unable to read sales plan: {path.name}"
            ) from exc
        try:
            return self._read_workbook(workbook, source)
        except SourceReadError as exc:
            raise SourceReadError(f"{path.name}：{exc}") from exc
        finally:
            workbook.close()

    def _read_workbook(
        self, workbook, source: SalesPlanSource
    ) -> tuple[list[SalesPlan], list[DataIssue]]:
        if source.sheet_name not in workbook.sheetnames:
            raise SourceReadError(
                f"计划表中不存在名为“{source.sheet_name}”的工作表"
            )
        sheet = workbook[source.sheet_name]
        header_row, columns, months = self._find_headers(sheet, source)
        missing = [month for month in source.required_months if month not in months]
        if missing:
            raise SourceReadError(
                f"工作表“{source.sheet_name}”的“{source.target_group}”分组"
                f"缺少必需月份：{', '.join(missing)}"
            )
        grouped: dict[str, list[SalesPlan]] = defaultdict(list)
        issues: list[DataIssue] = []
        for row_number, row in enumerate(
            sheet.iter_rows(
                min_row=header_row + 1,
                values_only=True,
            ),
            start=header_row + 1,
        ):
            if not any(
                value is not None and str(value).strip()
                for value in row
            ):
                continue
            asin = normalize_asin(row[columns["ASIN"]])
            if not asin:
                continue
            client_sku = str(
                row[columns["自定义SKU"]] or ""
            ).strip()
            key = ProductKey(asin, client_sku)
            try:
                targets = {
                    month: (
                        normalize_decimal(row[index])
                        if (
                            index < len(row)
                            and row[index] is not None
                            and str(row[index]).strip()
                        )
                        else Decimal("0")
                    )
                    for month, index in months.items()
                }
            except (NormalizationError, IndexError) as exc:
                issues.append(
                    DataIssue(
                        "INVALID_TARGET",
                        str(exc),
                        key,
                        (row_number,),
                    )
                )
                continue
            grouped[asin].append(
                SalesPlan(
                    key=key,
                    operator=str(
                        row[columns["运营"]] or ""
                    ).strip(),
                    product_name=str(
                        row[columns["产品中文名称"]] or ""
                    ).strip(),
                    monthly_targets=targets,
                    source_rows=(row_number,),
                    dataset_id=source.dataset_id,
                    country=source.country,
                )
            )
        plans, collapse_issues = self._collapse_rows(grouped)
        return plans, [*issues, *collapse_issues]

    @staticmethod
    def _collapse_rows(
        grouped: dict[str, list[SalesPlan]],
    ) -> tuple[list[SalesPlan], list[DataIssue]]:
        plans: list[SalesPlan] = []
        issues: list[DataIssue] = []
        for asin, rows in grouped.items():
            first = rows[0]
            if any(
                (
                    dict(item.monthly_targets)
                    != dict(first.monthly_targets)
                    or item.operator != first.operator
                    or item.product_name != first.product_name
                    or item.key.client_sku != first.key.client_sku
                )
                for item in rows[1:]
            ):
                issues.append(
                    DataIssue(
                        "PLAN_CONFLICT",
                        "重复商品的计划、运营或商品名称不一致",
                        first.key,
                        tuple(
                            row_number
                            for row in rows
                            for row_number in row.source_rows
                        ),
                        {
                            "targets": [
                                dict(row.monthly_targets)
                                for row in rows
                            ]
                        },
                    )
                )
                continue
            plans.append(
                SalesPlan(
                    first.key,
                    first.operator,
                    first.product_name,
                    first.monthly_targets,
                    tuple(
                        row_number
                        for row in rows
                        for row_number in row.source_rows
                    ),
                    first.dataset_id,
                    first.country,
                )
            )
        return plans, issues

    def _find_headers(
        self, sheet, source: SalesPlanSource
    ) -> tuple[int, dict[str, int], dict[str, int]]:
        rows = list(
            sheet.iter_rows(max_row=20, values_only=True)
        )
        for row_number, row in enumerate(rows, start=1):
            values = [
                str(value or "").strip()
                for value in row
            ]
            if not all(
                header in values
                for header in self.required_headers
            ):
                continue
            if row_number == 1:
                raise SourceReadError(
                    "计划表字段标题上方缺少分组标题"
                )
            columns = {
                header: values.index(header)
                for header in self.required_headers
            }
            group_values = [
                str(value or "").strip()
                for value in rows[row_number - 2]
            ]
            group_starts = [
                index
                for index, value in enumerate(group_values)
                if value in {
                    source.target_group,
                    f"{source.year}年{source.target_group}",
                }
            ]
            if len(group_starts) != 1:
                raise SourceReadError(
                    f"工作表“{source.sheet_name}”必须且只能包含一个"
                    f"“{source.target_group}”分组"
                )
            start = group_starts[0]
            end = next(
                (
                    index
                    for index in range(
                        start + 1, len(group_values)
                    )
                    if group_values[index]
                ),
                len(row),
            )
            if end - start < 12:
                raise SourceReadError(
                    f"“{source.target_group}”分组缺少月份列"
                )
            months: dict[str, int] = {}
            for month_number in range(1, 13):
                index = start + month_number - 1
                actual = self._month_key(row[index], source.year)
                expected = (
                    f"{source.year:04d}-{month_number:02d}"
                )
                october_float_ambiguity = (
                    month_number == 10
                    and actual == f"{source.year:04d}-01"
                    and str(row[index]).strip()
                    in {f"{source.year}.1", f"{source.year}.10"}
                )
                if actual != expected and not october_float_ambiguity:
                    raise SourceReadError(
                        f"“{source.target_group}”分组月份顺序或内容不正确"
                    )
                if month_number in source.months:
                    months[expected] = index
            # The first year anchors bare month numbers. Subsequent 12 -> 1
            # transitions advance the year, independently of the run date.
            expected_year, expected_number = source.year + 1, 1
            for index in range(start + 12, end):
                value = row[index]
                if value is None or not str(value).strip():
                    if all(v is None or not str(v).strip() for v in row[index:end]):
                        break
                    raise SourceReadError(
                        f"工作表“{source.sheet_name}”的“{source.target_group}”分组月份列中断"
                    )
                actual = self._month_key(value, expected_year)
                # Department 2 has an unlabelled amount block after targets.
                # Its explicit dates restart at the anchor year's January.
                if actual == f"{source.year:04d}-01":
                    break
                expected = f"{expected_year:04d}-{expected_number:02d}"
                october_float_ambiguity = (
                    expected_number == 10
                    and str(value).strip() in {
                        f"{expected_year}.1", f"{expected_year}.10"
                    }
                )
                if actual != expected and not october_float_ambiguity:
                    raise SourceReadError(
                        f"工作表“{source.sheet_name}”的“{source.target_group}”分组"
                        f"月份顺序或内容不正确：应为 {expected}"
                    )
                months[expected] = index
                expected_number += 1
                if expected_number == 13:
                    expected_year += 1
                    expected_number = 1
            return row_number, columns, months
        raise SourceReadError("未找到计划表字段标题")

    @staticmethod
    def _month_key(
        value: object, year: int
    ) -> str | None:
        normalized = normalize_month_header(value)
        if normalized is not None:
            return normalized
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and 1 <= value <= 12
        ):
            return f"{year:04d}-{value:02d}"
        return None
