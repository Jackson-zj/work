from __future__ import annotations

from pathlib import Path
from contextlib import contextmanager

import pytest


class RecordingProgress:
    def __init__(self):
        self.events = []

    @contextmanager
    def stage(self, name):
        self.events.append(("start", name))
        try:
            yield
        except BaseException:
            self.events.append(("failure", name))
            raise
        else:
            self.events.append(("complete", name))


class Locator:
    def __init__(self, count=1, appears_on_wait=False):
        self._count = count
        self.appears_on_wait = appears_on_wait
        self.clicks = 0
        self.waits = []

    def count(self):
        return self._count

    def wait_for(self, **kwargs):
        self.waits.append(kwargs)
        if self.appears_on_wait:
            self._count = 1
        if self._count == 0:
            raise RuntimeError("locator was not found")

    def is_visible(self):
        return self._count == 1

    def or_(self, other):
        return EitherLocator(self, other)

    def click(self):
        self.clicks += 1


class EitherLocator:
    def __init__(self, first, second):
        self.first = first
        self.second = second

    def wait_for(self, **kwargs):
        if not self.first.is_visible() and not self.second.is_visible():
            raise RuntimeError("neither locator was found")


class Download:
    def __init__(self):
        self.saved_as = None

    def save_as(self, path):
        self.saved_as = path
        Path(path).write_bytes(b"xlsx")


class DownloadEvent:
    def __init__(self, download):
        self.value = download

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class Page:
    def __init__(
        self,
        login=False,
        freeze=True,
        delayed_menu=False,
        export_excel=False,
    ):
        self.menu = Locator(0 if delayed_menu else 1, delayed_menu)
        self.login = Locator(1 if login else 0)
        self.freeze = Locator(1 if freeze else 0)
        self.download_option = Locator()
        self.normal_download = Locator(0 if export_excel else 1)
        self.export_excel = Locator(1 if export_excel else 0)
        self.download = Download()
        self.expected_timeout = None

    def locator(self, selector):
        assert selector == "button:has(i.kd-icon-menu)"
        return self.menu

    def get_by_role(self, role, name, exact=True):
        return {
            ("button", "立即登录"): self.login,
            ("button", "临时取消冻结"): self.freeze,
            ("option", "下载"): self.download_option,
            ("button", "普通下载"): self.normal_download,
            ("button", "导出为 Excel"): self.export_excel,
        }[(role, name)]

    def expect_download(self, timeout):
        self.expected_timeout = timeout
        return DownloadEvent(self.download)


def downloader(progress=None):
    from app.kdocs_browser import KDocsBrowserDownloader

    return KDocsBrowserDownloader(
        "https://www.kdocs.cn/l/source",
        Path("msedge.exe"),
        Path("profile"),
        timeout_seconds=900,
        progress=progress,
    )


class BrowserType:
    def __init__(self):
        self.calls = []

    def launch_persistent_context(self, **kwargs):
        self.calls.append(kwargs)
        raise RuntimeError("stop after launch")


class Runtime:
    def __init__(self, browser_type):
        self.chromium = browser_type

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_managed_chromium_launch_does_not_use_system_edge(tmp_path):
    from app.kdocs_browser import KDocsBrowserError, KDocsBrowserDownloader

    browser_type = BrowserType()
    value = KDocsBrowserDownloader(
        "https://www.kdocs.cn/l/source",
        tmp_path / "missing-msedge.exe",
        tmp_path / "profile",
        browser_engine="playwright_chromium",
        playwright_factory=lambda: Runtime(browser_type),
    )

    with pytest.raises(KDocsBrowserError):
        value.download(tmp_path / "plan.xlsx")

    assert browser_type.calls == [{
        "user_data_dir": str(tmp_path / "profile"),
        "headless": True,
        "accept_downloads": True,
    }]


def test_edge_launch_keeps_explicit_executable_path(tmp_path):
    from app.kdocs_browser import KDocsBrowserError, KDocsBrowserDownloader

    edge = tmp_path / "msedge.exe"
    edge.write_bytes(b"edge")
    browser_type = BrowserType()
    value = KDocsBrowserDownloader(
        "https://www.kdocs.cn/l/source",
        edge,
        tmp_path / "profile",
        browser_engine="edge",
        playwright_factory=lambda: Runtime(browser_type),
    )

    with pytest.raises(KDocsBrowserError):
        value.download(tmp_path / "plan.xlsx")

    assert browser_type.calls[0]["executable_path"] == str(edge)
    assert "channel" not in browser_type.calls[0]


def test_page_flow_handles_freeze_and_saves_browser_download(tmp_path):
    page = Page()
    destination = tmp_path / "download.xlsx"

    downloader().download_from_page(page, destination)

    assert page.freeze.clicks == 1
    assert page.menu.clicks == 1
    assert page.download_option.clicks == 1
    assert page.normal_download.clicks == 1
    assert page.expected_timeout == 900_000
    assert page.download.saved_as == str(destination)


def test_page_flow_exports_online_sheet_as_excel(tmp_path):
    page = Page(export_excel=True)
    destination = tmp_path / "download.xlsx"

    downloader().download_from_page(page, destination)

    assert page.normal_download.clicks == 0
    assert page.export_excel.clicks == 1
    assert page.expected_timeout == 900_000
    assert page.download.saved_as == str(destination)


def test_page_flow_reports_download_stages_in_order(tmp_path):
    page = Page()
    progress = RecordingProgress()

    downloader(progress).download_from_page(page, tmp_path / "download.xlsx")

    assert progress.events == [
        ("start", "查找并触发普通下载"),
        ("complete", "查找并触发普通下载"),
        ("start", "等待下载并保存临时文件"),
        ("complete", "等待下载并保存临时文件"),
    ]


def test_page_flow_does_not_require_freeze_prompt(tmp_path):
    page = Page(freeze=False)

    downloader().download_from_page(page, tmp_path / "download.xlsx")

    assert page.freeze.clicks == 0


def test_page_flow_waits_for_editor_menu_to_load(tmp_path):
    page = Page(delayed_menu=True)

    downloader().download_from_page(page, tmp_path / "download.xlsx")

    assert page.menu.waits
    assert page.menu.clicks == 1


def test_login_page_is_reported_without_starting_download(tmp_path):
    from app.kdocs_browser import KDocsLoginRequired

    page = Page(login=True)

    with pytest.raises(KDocsLoginRequired, match="login"):
        downloader().download_from_page(page, tmp_path / "download.xlsx")

    assert page.menu.clicks == 0
