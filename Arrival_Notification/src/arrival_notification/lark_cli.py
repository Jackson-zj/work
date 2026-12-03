from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import BaseRecord, FeishuResource


class LarkCliError(RuntimeError): pass


_BATCH_SIZE = 200
_MAX_JSON_CHARS = 16_000
_CREATE_FIELDS = (
    "系统订单号", "订单备注", "可组合数量", "运营",
    "建单时间", "修改时间", "处理状态", "备注", "处理时间",
)


class LarkCli:
    def __init__(self, executable="lark-cli.cmd", runner=subprocess.run, node_finder=shutil.which):
        self.executable, self.runner, self.node_finder = executable, runner, node_finder

    def command_prefix(self) -> list[str]:
        executable = Path(self.executable)
        if executable.suffix.lower() != ".cmd" or not executable.is_absolute():
            return [self.executable]
        node = self.node_finder("node")
        entry = executable.parent / "node_modules" / "@larksuite" / "cli" / "scripts" / "run.js"
        if not node or not entry.is_file():
            raise LarkCliError("lark-cli Node entry unavailable")
        return [node, str(entry)]

    def run(self, args: Sequence[str], *, identity="bot") -> dict:
        completed = self.runner([*self.command_prefix(), *args, "--as", identity, "--format", "json"],
            text=True, encoding="utf-8", capture_output=True, check=False)
        stream = completed.stdout if completed.returncode == 0 else completed.stderr
        if not stream:
            raise LarkCliError("lark-cli returned no JSON output")
        try: envelope = json.loads(stream)
        except json.JSONDecodeError as exc: raise LarkCliError("invalid lark-cli JSON") from exc
        if completed.returncode != 0 or envelope.get("ok") is not True:
            raise LarkCliError(str((envelope.get("error") or {}).get("message") or "lark-cli failed"))
        return envelope.get("data") or {}

    def send_private_card(self, open_id: str, card: dict) -> None:
        self.run(["im","+messages-send","--user-id",open_id,"--msg-type","interactive","--content",json.dumps(card,ensure_ascii=False)])

    def grant_base_owner(self, token: str, open_id: str) -> None:
        self.run(["drive","+member-add","--token",token,"--type","bitable","--member-type","openid",
                  "--member-id",open_id,"--perm","full_access","--yes"])

    def create_base(self, name: str, table_name: str) -> dict:
        fields = [
            {"name":"系统订单号","type":"text"},{"name":"订单备注","type":"text"},
            {"name":"可组合数量","type":"text"},{"name":"运营","type":"user","multiple":False},
            {"name":"建单时间","type":"datetime","style":{"format":"yyyy-MM-dd HH:mm"}},
            {"name":"修改时间","type":"datetime","style":{"format":"yyyy-MM-dd HH:mm"}},
            {"name":"处理状态","type":"select","multiple":False,"options":[{"name":"待处理"},{"name":"已处理"}]},
            {"name":"处理时间","type":"datetime","style":{"format":"yyyy-MM-dd HH:mm"}}, {"name":"备注","type":"text"},
        ]
        return self.run(["base","+base-create","--name",name,"--table-name",table_name,
                         "--time-zone","Asia/Shanghai","--fields",json.dumps(fields,ensure_ascii=False)])

    def ensure_composable_quantity_field(self, resource: FeishuResource) -> None:
        offset = 0
        while True:
            data = self.run([
                "base", "+field-list", "--base-token", resource.app_token,
                "--table-id", resource.table_id, "--offset", str(offset), "--limit", "200",
            ])
            fields = data.get("items") or data.get("fields") or []
            quantity_field = next((
                field for field in fields
                if (field.get("name") or field.get("field_name")) == "可组合数量"
            ), None)
            if quantity_field:
                if quantity_field.get("type") == "text":
                    return
                field_id = quantity_field.get("field_id") or quantity_field.get("id")
                if not field_id:
                    raise LarkCliError("composable quantity field missing identifier")
                self.run([
                    "base", "+field-update", "--base-token", resource.app_token,
                    "--table-id", resource.table_id, "--field-id", str(field_id),
                    "--json", json.dumps(
                        {"name": "可组合数量", "type": "text"}, ensure_ascii=False
                    ), "--yes",
                ])
                return
            if not data.get("has_more"):
                break
            offset = int(data.get("next_offset") or (offset + len(fields)))
        self.run([
            "base", "+field-create", "--base-token", resource.app_token,
            "--table-id", resource.table_id, "--json",
            json.dumps({"name": "可组合数量", "type": "text"}, ensure_ascii=False),
        ])

    def ensure_base(self, repo, owner_open_id: str) -> FeishuResource:
        saved = repo.get_feishu_resource()
        if saved:
            return FeishuResource(*saved)
        existing = self.find_existing_base("到货提醒", "到货提醒")
        if existing:
            self.grant_base_owner(existing.app_token, owner_open_id)
            repo.set_feishu_resource(existing.app_token, existing.table_id, existing.base_url)
            return existing
        data = self.create_base("到货提醒", "到货提醒")
        base = data.get("base") or data.get("base_info") or data
        table = data.get("table") or {}
        token = base.get("base_token") or base.get("app_token") or base.get("token")
        table_id = data.get("table_id") or table.get("table_id") or table.get("id")
        base_url = base.get("url") or base.get("base_url")
        if not all((token, table_id, base_url)):
            raise LarkCliError("base-create response missing identifiers")
        self.grant_base_owner(token, owner_open_id)
        repo.set_feishu_resource(token, table_id, base_url)
        return FeishuResource(token, table_id, base_url)

    def find_existing_base(self, base_name: str, table_name: str) -> FeishuResource | None:
        data = self.run(["drive", "files", "list", "--order-by", "CreatedTime", "--direction", "DESC", "--page-size", "200"])
        matches = [item for item in data.get("files", [])
                   if item.get("name") == base_name and item.get("type") == "bitable"]
        if not matches:
            return None
        newest = max(matches, key=lambda item: int(item.get("created_time") or 0))
        tables = self.run(["base", "+table-list", "--base-token", str(newest["token"])])
        table = next((item for item in tables.get("tables", []) if item.get("name") == table_name), None)
        if not table:
            raise LarkCliError(f"existing Base has no table named {table_name}")
        return FeishuResource(str(newest["token"]), str(table.get("table_id") or table.get("id")), str(newest["url"]))

    @staticmethod
    def _select_name(value) -> str:
        if isinstance(value, list):
            value = value[0] if value else ""
        if isinstance(value, dict):
            value = value.get("name") or value.get("text") or ""
        return str(value or "")

    @staticmethod
    def _user_name(value) -> str:
        if value in (None, "", []):
            return ""
        if isinstance(value, list):
            value = value[0] if value else ""
        if isinstance(value, dict):
            name = value.get("name") or value.get("text")
            if name:
                return str(name)
        raise LarkCliError("invalid user field response")

    @staticmethod
    def _integer(value) -> int:
        if value in (None, "", []):
            return 0
        if isinstance(value, list):
            value = value[0] if value else 0
        if isinstance(value, dict):
            value = value.get("value", value.get("number", value.get("text", 0)))
        try:
            return int(float(value))
        except (TypeError, ValueError) as exc:
            raise LarkCliError("invalid number field response") from exc

    @staticmethod
    def _quantities(value) -> tuple[int, int]:
        if isinstance(value, list):
            value = value[0] if value else ""
        if isinstance(value, dict):
            value = value.get("text", value.get("value", value.get("number", "")))
        text = str(value or "").strip()
        if not text:
            return 0, 0
        parts = text.split("/", 1)
        try:
            available = int(float(parts[0]))
            required = int(float(parts[1])) if len(parts) == 2 else 0
        except (TypeError, ValueError) as exc:
            raise LarkCliError("invalid composable quantity response") from exc
        return available, required

    @staticmethod
    def _local_datetime(value: str) -> datetime:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
        return parsed.replace(microsecond=0)

    @staticmethod
    def _record_rows(data: dict) -> list[dict]:
        if "records" in data:
            rows = data.get("records") or []
            if not isinstance(rows, list):
                raise LarkCliError("invalid record response")
            return rows
        if "items" in data:
            rows = data.get("items") or []
            if not isinstance(rows, list):
                raise LarkCliError("invalid record response")
            return rows
        fields = data.get("fields")
        values = data.get("data")
        record_ids = data.get("record_id_list")
        if not all(isinstance(item, list) for item in (fields, values, record_ids)):
            raise LarkCliError("invalid columnar record response")
        if len(values) != len(record_ids) or any(
            not isinstance(row, list) or len(row) != len(fields) for row in values
        ):
            raise LarkCliError("invalid columnar record response")
        return [
            {"record_id": record_id, "fields": dict(zip(fields, row))}
            for record_id, row in zip(record_ids, values)
        ]

    def list_records(self, resource: FeishuResource) -> list[BaseRecord]:
        result, offset = [], 0
        while True:
            data = self.run(["base","+record-list","--base-token",resource.app_token,"--table-id",resource.table_id,
                             "--offset",str(offset),"--limit","200"])
            rows = self._record_rows(data)
            for row in rows:
                f = row.get("fields") or row
                parse = lambda v: self._local_datetime(v) if v else datetime.min
                available, required = self._quantities(f.get("可组合数量"))
                result.append(BaseRecord(str(row.get("record_id") or row.get("id")), str(f.get("系统订单号") or ""),
                    str(f.get("订单备注") or ""), self._user_name(f.get("运营")), parse(f.get("建单时间")), parse(f.get("修改时间")),
                    self._select_name(f.get("处理状态")) or "待处理", parse(f.get("处理时间")) if f.get("处理时间") else None,
                    str(f.get("备注") or ""), available, required))
            if not data.get("has_more"): return result
            offset = int(data.get("next_offset") or (offset + len(rows)))

    @staticmethod
    def _fields(row: BaseRecord, operator_open_ids: dict[str, str]) -> dict:
        fields = {"系统订单号":row.order_code,"订单备注":row.description,
            "可组合数量":f"{row.composable_quantity}/{row.required_quantity}",
            "运营":[{"id":operator_open_ids[row.operator]}],
            "建单时间":row.add_time.strftime("%Y-%m-%d %H:%M:%S"),"修改时间":row.update_time.strftime("%Y-%m-%d %H:%M:%S"),
            "处理状态":row.status,"备注":row.user_note}
        if row.handled_at: fields["处理时间"] = row.handled_at.strftime("%Y-%m-%d %H:%M:%S")
        return fields

    @staticmethod
    def _batches(rows, size=_BATCH_SIZE):
        for start in range(0, len(rows), size):
            yield rows[start:start + size]

    @staticmethod
    def _payload_batches(rows, build_payload):
        batch = []
        for row in rows:
            candidate = [*batch, row]
            payload = json.dumps(build_payload(candidate), ensure_ascii=False)
            if len(candidate) > _BATCH_SIZE or len(payload) > _MAX_JSON_CHARS:
                if not batch:
                    raise LarkCliError("single Base record exceeds safe command length")
                yield json.dumps(build_payload(batch), ensure_ascii=False)
                batch = [row]
                payload = json.dumps(build_payload(batch), ensure_ascii=False)
                if len(payload) > _MAX_JSON_CHARS:
                    raise LarkCliError("single Base record exceeds safe command length")
            else:
                batch = candidate
        if batch:
            yield json.dumps(build_payload(batch), ensure_ascii=False)

    def apply_changes(
        self, resource: FeishuResource, changes, operator_open_ids: dict[str, str]
    ) -> None:
        write_rows = [*changes.create, *changes.update]
        missing = {
            row.operator for row in write_rows
            if row.operator not in operator_open_ids
        }
        if missing:
            raise LarkCliError(f"{len(missing)} operator mapping(s) missing")
        common = ["--base-token",resource.app_token,"--table-id",resource.table_id]
        def create_payload(batch):
            mappings = [self._fields(row, operator_open_ids) for row in batch]
            return {
                "fields": list(_CREATE_FIELDS),
                "rows": [[fields.get(name) for name in _CREATE_FIELDS] for fields in mappings],
            }

        for payload in self._payload_batches(changes.create, create_payload):
            self.run(["base","+record-batch-create",*common,"--json",payload])

        def update_payload(batch):
            return {"update_records": {
                row.record_id: self._fields(row, operator_open_ids) for row in batch
            }}

        for payload in self._payload_batches(changes.update, update_payload):
            self.run(["base","+record-batch-update",*common,"--json",payload])
        if changes.delete:
            args = ["base","+record-delete",*common]
            for row in changes.delete: args += ["--record-id",row.record_id]
            self.run([*args,"--yes"])
