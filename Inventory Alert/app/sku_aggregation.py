from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from app.models import DataIssue, SalesPlan


class SkuMappingError(RuntimeError):
    pass


class SkuMapping(dict[str, str]):
    def __init__(self) -> None:
        super().__init__()
        self.conflicts: dict[str, tuple[str, ...]] = {}


SOURCE_HEADER = "产品编号"
TARGET_HEADER_PREFIX = "产品编号-改"


def load_sku_mapping(path: Path) -> SkuMapping:
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise SkuMappingError(f"Unable to read SKU mapping: {path}") from exc
    try:
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            raise SkuMappingError("SKU mapping workbook is empty")
        names = [str(value or "").strip() for value in header]
        try:
            source_column = names.index(SOURCE_HEADER)
            target_column = next(
                index for index, name in enumerate(names)
                if name.startswith(TARGET_HEADER_PREFIX)
            )
        except (ValueError, StopIteration) as exc:
            raise SkuMappingError(
                "SKU mapping headers must contain 产品编号 and 产品编号-改"
            ) from exc

        mapping = SkuMapping()
        targets_by_source: dict[str, set[str]] = defaultdict(set)
        for row_number, row in enumerate(rows, start=2):
            source = _cell(row, source_column)
            target = _cell(row, target_column)
            if not source and not target:
                continue
            if not source or not target:
                raise SkuMappingError(
                    f"SKU mapping row {row_number} contains a blank value"
                )
            targets_by_source[source].add(target)
            mapping.setdefault(source, target)
        mapping.conflicts = {
            source: tuple(sorted(targets))
            for source, targets in targets_by_source.items()
            if len(targets) > 1
        }
        return mapping
    finally:
        workbook.close()


def group_mapped_plans(
    plans: list[SalesPlan], mapping: dict[str, str]
) -> tuple[list[SalesPlan], list[DataIssue]]:
    mapped_groups: dict[tuple[str, str], list[tuple[int, SalesPlan]]] = (
        defaultdict(list)
    )
    output: list[tuple[int, SalesPlan]] = []
    issues: list[DataIssue] = []
    mapped_targets = set(mapping.values())
    conflicts = getattr(mapping, "conflicts", {})
    for index, plan in enumerate(plans):
        sku = plan.key.client_sku.strip()
        if sku in conflicts:
            issues.append(DataIssue(
                "SKU_MAPPING_CONFLICT",
                f"SKU {sku} 映射到多个目标",
                plan.key,
                plan.source_rows,
                {"targets": conflicts[sku]},
            ))
            continue
        target = mapping.get(sku)
        if target is None and sku in mapped_targets:
            target = sku
        if target is None:
            output.append((index, plan))
        else:
            mapped_groups[(plan.dataset_id, target)].append((index, plan))

    for (_dataset_id, target), indexed_members in mapped_groups.items():
        members = [plan for _, plan in indexed_members]
        canonicals = [
            plan for plan in members
            if plan.key.client_sku.strip() == target
        ]
        if not canonicals:
            first = members[0]
            issues.append(DataIssue(
                "SKU_MAPPING_TARGET_MISSING",
                f"映射目标 SKU {target} 未出现在对应计划数据集中",
                first.key,
                tuple(row for plan in members for row in plan.source_rows),
                {"target_sku": target},
            ))
            continue
        canonical = canonicals[0]
        if any(
            item.key.asin != canonical.key.asin
            or item.operator != canonical.operator
            or item.product_name != canonical.product_name
            or dict(item.monthly_targets) != dict(canonical.monthly_targets)
            for item in canonicals[1:]
        ):
            issues.append(DataIssue(
                "SKU_MAPPING_TARGET_CONFLICT",
                f"映射目标 SKU {target} 对应多条冲突计划",
                canonical.key,
                tuple(row for item in canonicals for row in item.source_rows),
            ))
            continue
        months = {
            month
            for member in members
            for month in member.monthly_targets
        }
        targets = {
            month: sum(
                (
                    member.monthly_targets.get(month, Decimal("0"))
                    for member in members
                ),
                Decimal("0"),
            )
            for month in sorted(months)
        }
        member_asins = tuple(dict.fromkeys(
            member.key.asin for member in members
        ))
        aggregate = replace(
            canonical,
            monthly_targets=targets,
            source_rows=tuple(sorted({
                row for member in members for row in member.source_rows
            })),
            aggregate_member_asins=member_asins,
        )
        output.append((min(index for index, _ in indexed_members), aggregate))

    output.sort(key=lambda item: item[0])
    return [plan for _, plan in output], issues


def _cell(row: tuple[object, ...], index: int) -> str:
    if index >= len(row):
        return ""
    return str(row[index] or "").strip()
