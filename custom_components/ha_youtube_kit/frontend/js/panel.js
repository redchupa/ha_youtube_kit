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
