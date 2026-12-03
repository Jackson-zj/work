from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path


class KDocsBrowserError(RuntimeError):
    pass


class KDocsLoginRequired(KDocsBrowserError):
    pass


class KDocsBrowserDownloader:
    def __init__(
        self,
        share_url: str,
        edge_path: Path,
        profile_dir: Path,
        timeout_seconds: int = 900,
        headless: bool = True,
        playwright_factory=None,
        progress=None,
        browser_engine: str = "playwright_chromium",
    ):
        self.share_url = share_url
        self.edge_path = edge_path
        self.profile_dir = profile_dir
        self.timeout_ms = timeout_seconds * 1000
        self.headless = headless
        self.playwright_factory = playwright_factory
        self.progress = progress
        self.browser_engine = browser_engine

    def _stage(self, name: str):
        if self.progress is None:
            return nullcontext()
        return self.progress.stage(name)

    def download(self, destination: Path) -> None:
        if not self.share_url:
            raise KDocsBrowserError("KDocs share URL is not configured")
        if self.browser_engine == "edge" and not self.edge_path.is_file():
            raise KDocsBrowserError("Microsoft Edge executable was not found")
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        factory = self.playwright_factory
        if factory is None:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise KDocsBrowserError("Playwright is not installed") from exc
            factory = sync_playwright
        try:
            with factory() as runtime:
                with self._stage("启动浏览器"):
                    launch_options = dict(
                        user_data_dir=str(self.profile_dir),
                        headless=self.headless,
                        accept_downloads=True,
                    )
                    if self.browser_engine != "playwright_chromium":
                        launch_options["executable_path"] = str(
                            self.edge_path
                        )
                    context = runtime.chromium.launch_persistent_context(
                        **launch_options
                    )
                try:
                    with self._stage("打开金山文档"):
                        page = (
                            context.pages[0]
                            if context.pages
                            else context.new_page()
                        )
                        page.goto(
                            self.share_url,
                            wait_until="domcontentloaded",
                            timeout=min(self.timeout_ms, 60_000),
                        )
                    self.download_from_page(page, destination)
                finally:
                    context.close()
        except KDocsBrowserError:
            raise
        except Exception as exc:
            raise KDocsBrowserError("KDocs browser download failed") from exc

    def download_from_page(self, page, destination: Path) -> None:
        with self._stage("查找并触发普通下载"):
            login = page.get_by_role("button", name="立即登录", exact=True)
            if login.count() == 1:
                raise KDocsLoginRequired(
                    "KDocs login is required; run the visible login script"
                )

            menu = page.locator("button:has(i.kd-icon-menu)")
            try:
                menu.wait_for(
                    state="visible", timeout=min(self.timeout_ms, 60_000)
                )
            except Exception as exc:
                if login.count() == 1:
                    raise KDocsLoginRequired(
                        "KDocs login is required; run the visible login script"
                    ) from exc
                raise KDocsBrowserError(
                    "KDocs main menu was not found"
                ) from exc
            if menu.count() != 1:
                raise KDocsBrowserError("KDocs main menu was not found")

            freeze = page.get_by_role(
                "button", name="临时取消冻结", exact=True
            )
            if freeze.count() == 1:
                freeze.click()

            menu.click()

            download_option = page.get_by_role(
                "option", name="下载", exact=True
            )
            if download_option.count() != 1:
                raise KDocsBrowserError(
                    "KDocs download option was not found"
                )
            download_option.click()

            normal_download = page.get_by_role(
                "button", name="普通下载", exact=True
            )
            export_excel = page.get_by_role(
                "button", name="导出为 Excel", exact=True
            )
            normal_download.or_(export_excel).wait_for(
                state="visible", timeout=min(self.timeout_ms, 60_000)
            )
            if normal_download.is_visible():
                download_action = normal_download
            elif export_excel.is_visible():
                download_action = export_excel
            else:
                raise KDocsBrowserError(
                    "KDocs download action was not found"
                )

        with self._stage("等待下载并保存临时文件"):
            with page.expect_download(
                timeout=self.timeout_ms
            ) as download_event:
                download_action.click()
            download_event.value.save_as(str(destination))
