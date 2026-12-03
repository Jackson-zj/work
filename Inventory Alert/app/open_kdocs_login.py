from __future__ import annotations

import logging
import subprocess
from app.config import Settings


LOGGER = logging.getLogger("inventory_alert.kdocs_login")


class LoginLaunchError(RuntimeError):
    pass


def _wait_until_closed(page) -> None:
    while not page.is_closed():
        try:
            page.wait_for_timeout(250)
        except Exception:
            if page.is_closed():
                return
            raise


def _sync_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise LoginLaunchError("Playwright is not installed") from exc
    return sync_playwright


def launch_login(
    settings: Settings,
    starter=subprocess.Popen,
    playwright_factory=None,
) -> None:
    if not settings.kdocs_share_url:
        raise LoginLaunchError("KDocs share URL is not configured")
    settings.kdocs_profile_dir.mkdir(parents=True, exist_ok=True)
    if settings.kdocs_browser_engine == "playwright_chromium":
        factory = playwright_factory or _sync_playwright()
        try:
            with factory() as runtime:
                context = runtime.chromium.launch_persistent_context(
                    user_data_dir=str(settings.kdocs_profile_dir),
                    headless=False,
                    channel="chrome",
                )
                pages = context.pages
                page = pages[0] if pages else context.new_page()
                page.goto(settings.kdocs_share_url)
                _wait_until_closed(page)
        except LoginLaunchError:
            raise
        except Exception as exc:
            raise LoginLaunchError(
                "Unable to launch Playwright Chromium login window"
            ) from exc
        return

    executable = settings.kdocs_edge_path
    if not executable.is_file():
        raise LoginLaunchError("Microsoft Edge executable was not found")
    starter([
        str(executable),
        f"--user-data-dir={settings.kdocs_profile_dir}",
        "--no-first-run",
        settings.kdocs_share_url,
    ])


def cli() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        launch_login(Settings.from_env())
    except Exception as exc:
        LOGGER.error("Unable to open KDocs login browser: %s", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
