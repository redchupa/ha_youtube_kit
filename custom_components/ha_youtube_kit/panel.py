"""Custom sidebar panel registration for YouTube Watch Kit (zero external CDN)."""
from __future__ import annotations

import os
import time

from homeassistant.components.frontend import (
    async_remove_panel as frontend_remove_panel,
)
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.core import HomeAssistant

from .const import PANEL_ICON, PANEL_TITLE, PANEL_URL

_REGISTERED_HASS_IDS: set[int] = set()

_PANEL_JS = r"""
if (!customElements.get('ha-youtube-kit-panel')) {
  customElements.define('ha-youtube-kit-panel', class extends HTMLElement {
    connectedCallback() {
      if (this._initialized) return;
      this._initialized = true;
      this.style.cssText = 'display:block;width:100%;height:100%;overflow:auto;';
      this._loadHTML();
    }
    set hass(hass) {
      this._hass = hass;
      window.__ytKitHass = hass;
      if (!this._tokenSent && hass && hass.auth && hass.auth.data && hass.auth.data.access_token) {
        this._tokenSent = true;
        if (this._resolveToken) this._resolveToken(hass.auth.data.access_token);
      }
      if (typeof window.__ytKitOnHassUpdate === 'function') {
        window.__ytKitOnHassUpdate(hass);
      }
    }
    async _loadHTML() {
      try {
        const resp = await fetch('/ha_youtube_kit_panel/panel.html?t=' + Date.now());
        if (!resp.ok) throw new Error('panel.html fetch failed');
        const html = await resp.text();
        const self = this;
        window.__ytKitGetToken = function() {
          return new Promise(function(resolve, reject) {
            if (self._hass && self._hass.auth && self._hass.auth.data && self._hass.auth.data.access_token) {
              resolve(self._hass.auth.data.access_token);
            } else {
              self._resolveToken = resolve;
              setTimeout(() => reject(new Error('timeout')), 5000);
            }
          });
        };
        const styleMatch = html.match(/<style>([\s\S]*?)<\/style>/);
        if (styleMatch) {
          const style = document.createElement('style');
          style.textContent = styleMatch[1];
          this.appendChild(style);
        }
        const bodyMatch = html.match(/<body[^>]*>([\s\S]*?)<\/body>/);
        if (bodyMatch) {
          const div = document.createElement('div');
          div.innerHTML = bodyMatch[1].replace(/<script[\s\S]*?<\/script>/gi, '');
          this.appendChild(div);
        }
        window.__ytKitPanel = this;
        if (!window.__ytKitScriptLoaded) {
          window.__ytKitScriptLoaded = true;
          const scriptRe = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
          let m;
          while ((m = scriptRe.exec(html)) !== null) {
            const script = document.createElement('script');
            script.textContent = m[2];
            document.head.appendChild(script);
          }
        } else {
          setTimeout(() => {
            if (typeof window.__ytKitInit === 'function') window.__ytKitInit();
          }, 80);
        }
      } catch (err) {
        this.innerHTML = '<p style="color:#ef4444;padding:24px">Failed to load panel: ' + err.message + '</p>';
      }
    }
  });
}
"""


def _write_panel_js_sync(js_dir: str, path: str) -> None:
    os.makedirs(js_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(_PANEL_JS)


async def async_setup_panel(hass: HomeAssistant) -> None:
    hass_id = id(hass)
    if hass_id in _REGISTERED_HASS_IDS:
        return

    panel_dir = os.path.join(os.path.dirname(__file__), "frontend")
    js_dir = os.path.join(panel_dir, "js")
    await hass.async_add_executor_job(
        _write_panel_js_sync, js_dir, os.path.join(js_dir, "panel.js")
    )

    await hass.http.async_register_static_paths(
        [
            StaticPathConfig("/ha_youtube_kit_panel", panel_dir, False),
            StaticPathConfig("/ha_youtube_kit_panel/js", js_dir, False),
        ]
    )

    await async_register_panel(
        hass,
        webcomponent_name="ha-youtube-kit-panel",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        frontend_url_path=PANEL_URL,
        js_url=f"/ha_youtube_kit_panel/js/panel.js?t={int(time.time())}",
        require_admin=False,
    )
    _REGISTERED_HASS_IDS.add(hass_id)


async def async_remove_panel(hass: HomeAssistant) -> None:
    hass_id = id(hass)
    if hass_id not in _REGISTERED_HASS_IDS:
        return
    frontend_remove_panel(hass, PANEL_URL)
    _REGISTERED_HASS_IDS.discard(hass_id)
