// The BBQ page in Home Assistant's sidebar: the Pi's page in an iframe.
// It shares this window's origin, so the page reads `window.parent.__bbqHass`
// (set below) to call the API with Home Assistant's login (frontend/ha-host.js).
class BbqThermometerPanel extends HTMLElement {
  set hass(hass) {
    window.__bbqHass = hass;
    this._render();
    if (this._menu) this._menu.hass = hass;
  }

  set narrow(narrow) {
    this._narrow = narrow;
    this._render();
  }

  set panel(_panel) {}

  _render() {
    if (!this._frame) {
      // The element around a custom panel has no height of its own, so 100% would be
      // nothing and the iframe would fall back to 150px: fill the window instead,
      // less the safe-area padding Home Assistant puts around the panel.
      this.style.cssText = 'display:flex;flex-direction:column;' +
        'height:calc(100dvh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px));';
      this._bar = document.createElement('div');
      this._bar.style.cssText = 'display:none;align-items:center;height:56px;padding:0 4px;' +
        'background:var(--app-header-background-color);color:var(--app-header-text-color, white);';
      this._menu = document.createElement('ha-menu-button');
      this._bar.appendChild(this._menu);
      const title = document.createElement('div');
      title.textContent = 'BBQ';
      title.style.cssText = 'margin-left:8px;font-size:20px;';
      this._bar.appendChild(title);
      this._frame = document.createElement('iframe');
      this._frame.src = '/bbq_thermometer/page/';
      this._frame.title = 'BBQ';
      this._frame.style.cssText = 'border:0;width:100%;flex:1;display:block;';
      this.appendChild(this._bar);
      this.appendChild(this._frame);
    }
    // On a phone the sidebar is hidden: show Home Assistant's menu button to open it.
    this._bar.style.display = this._narrow ? 'flex' : 'none';
    if (this._menu) {
      this._menu.narrow = this._narrow;
      if (window.__bbqHass) this._menu.hass = window.__bbqHass;
    }
  }
}

if (!customElements.get('bbq-thermometer-panel')) {
  customElements.define('bbq-thermometer-panel', BbqThermometerPanel);
}
