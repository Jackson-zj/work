from pathlib import Path


def test_wait_for_login_window_treats_user_close_as_success():
    from app.open_kdocs_login import _wait_until_closed

    class ClosingPage:
        def __init__(self):
            self.closed = False

        def is_closed(self):
            return self.closed

        def wait_for_timeout(self, _milliseconds):
            self.closed = True
            raise RuntimeError("target closed")

    _wait_until_closed(ClosingPage())


def test_launch_login_uses_dedicated_profile_and_visible_edge(tmp_path):
    from app.config import Settings
    from app.open_kdocs_login import launch_login

    edge = tmp_path / "msedge.exe"
    edge.write_bytes(b"edge")
    profile = tmp_path / "profile"
    settings = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        kdocs_edge_path=edge,
        kdocs_profile_dir=profile,
        kdocs_browser_engine="edge",
    )
    calls = []

    launch_login(settings, starter=lambda args: calls.append(args))

    assert calls == [[
        str(edge),
        f"--user-data-dir={profile}",
        "--no-first-run",
        settings.kdocs_share_url,
    ]]


def test_launch_login_rejects_missing_edge(tmp_path):
    import pytest

    from app.config import Settings
    from app.open_kdocs_login import LoginLaunchError, launch_login

    settings = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        kdocs_edge_path=Path(tmp_path / "missing.exe"),
        kdocs_profile_dir=tmp_path / "profile",
        kdocs_browser_engine="edge",
    )

    with pytest.raises(LoginLaunchError, match="Edge"):
        launch_login(settings, starter=lambda _args: None)


def test_launch_login_uses_playwright_api_for_visible_chromium(tmp_path):
    from app.config import Settings
    from app.open_kdocs_login import launch_login

    profile = tmp_path / "chromium-profile"
    settings = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        kdocs_profile_dir=profile,
        kdocs_browser_engine="playwright_chromium",
    )
    class Page:
        def __init__(self):
            self.urls = []
            self.waits = []
            self.closed_checks = 0

        def goto(self, url):
            self.urls.append(url)

        def wait_for_timeout(self, milliseconds):
            self.waits.append(milliseconds)

        def is_closed(self):
            self.closed_checks += 1
            return self.closed_checks > 1

    class Context:
        def __init__(self):
            self.page = Page()

        @property
        def pages(self):
            return [self.page]

    class Chromium:
        def __init__(self):
            self.calls = []
            self.context = Context()

        def launch_persistent_context(self, **options):
            self.calls.append(options)
            return self.context

    class Runtime:
        def __init__(self):
            self.chromium = Chromium()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    runtime = Runtime()

    launch_login(
        settings,
        starter=lambda _args: (_ for _ in ()).throw(
            AssertionError("subprocess must not launch bundled Chromium")
        ),
        playwright_factory=lambda: runtime,
    )

    assert runtime.chromium.calls == [{
        "user_data_dir": str(profile),
        "headless": False,
        "channel": "chrome",
    }]
    assert runtime.chromium.context.page.urls == [settings.kdocs_share_url]
    assert runtime.chromium.context.page.waits == [250]
