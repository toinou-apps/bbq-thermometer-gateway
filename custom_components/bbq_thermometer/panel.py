"""The "BBQ" sidebar panel: serves the page's files and registers the panel.

page_files/ is bbq/static/ copied byte for byte (tests_ha/test_core_copy.py).
The page's HTML asks for /static/...; it is served here with those paths
moved under /bbq_thermometer/static/ and frontend/ha-host.js loaded first,
which points the page at Home Assistant (see page.py).

The HTML and the scripts hold no data, so they are served without login,
as Home Assistant's own frontend files are; every API call needs it.
"""

from __future__ import annotations

import re
from pathlib import Path

from aiohttp import web

from homeassistant.components import panel_custom
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant

HERE = Path(__file__).parent
PAGE_DIR = HERE / "page_files"
FRONTEND_DIR = HERE / "frontend"
BASE = "/bbq_thermometer"
STATIC_URL = f"{BASE}/static"
FRONTEND_URL = f"{BASE}/frontend"
PAGE_URL = f"{BASE}/page/"
PANEL_PATH = "bbq-thermometer"
PANEL_ELEMENT = "bbq-thermometer-panel"


def page_html(source: str, version: str) -> str:
    """The Pi's index.html, pointed at this integration's copies of its files."""
    html = source.replace('"/static/', f'"{STATIC_URL}/')
    # The page's own ?v=N, plus the integration's version: after an update through HACS the
    # browser fetches every script again, never mixing a cached one with a newer ha-host.js.
    html = re.sub(r'(\?v=[\w.-]+)"', rf'\1-{version}"', html)
    host = f'<script src="{FRONTEND_URL}/ha-host.js?v={version}"></script>\n  '
    first = html.index("<script src=")
    return html[:first] + host + html[first:]


class PageView(HomeAssistantView):
    url = PAGE_URL
    name = "bbq_thermometer:page"
    requires_auth = False  # an iframe can't send the login header; the page holds no data

    def __init__(self, html: str) -> None:
        self._html = html

    async def get(self, request: web.Request) -> web.Response:
        return web.Response(text=self._html, content_type="text/html",
                            headers={"Cache-Control": "no-cache"})


async def async_setup_panel(hass: HomeAssistant, version: str) -> None:
    source = await hass.async_add_executor_job((PAGE_DIR / "index.html").read_text, "utf-8")
    hass.http.register_view(PageView(page_html(source, version)))
    await hass.http.async_register_static_paths([
        StaticPathConfig(STATIC_URL, str(PAGE_DIR), cache_headers=False),
        StaticPathConfig(FRONTEND_URL, str(FRONTEND_DIR), cache_headers=False),
    ])
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title="BBQ",
        sidebar_icon="mdi:grill",
        module_url=f"{FRONTEND_URL}/panel.js?v={version}",
        require_admin=False,
    )
