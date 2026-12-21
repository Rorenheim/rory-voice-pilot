// Stand-in for Decky Loader: the components, hooks and call function the interface expects, on plain HTML.
const { Component, createElement } = lib.preact;
const { useEffect, useState, useRef } = lib.preactHooks;
const e = createElement;

let nextId = 1;
let sendToRory = null;
const waiting = {};
function request(name, args) {
  return new Promise((resolve) => {
    const id = nextId++;
    waiting[id] = resolve;
    sendToRory(JSON.stringify({ id, name, args }));
  });
}

const DFL = {
  staticClasses: { Title: "title" },
  PanelSection: (p) => e("section", null, p.title ? e("h2", null, p.title) : null, p.children),
  PanelSectionRow: (p) => e("div", { class: "row" }, p.children),
  Focusable: (p) => e("div", { style: p.style }, p.children),
  ButtonItem: (p) => e("div", { class: "field" },
    p.label ? e("span", { class: "label" }, p.label) : null,
    e("button", { disabled: !!p.disabled, onClick: p.onClick }, p.children),
    p.description ? e("small", null, p.description) : null),
  ToggleField: (p) => e("label", { class: "toggle" },
    e("span", null, p.label, p.description ? e("small", null, p.description) : null),
    e("input", { type: "checkbox", role: "switch", checked: !!p.checked, disabled: !!p.disabled,
      onChange: (ev) => p.onChange && p.onChange(ev.currentTarget.checked) })),
  TextField: (p) => e("label", { class: "field" },
    p.label ? e("span", { class: "label" }, p.label) : null,
    e("input", { type: p.bIsPassword ? "password" : "text", value: p.value == null ? "" : p.value, disabled: !!p.disabled,
      autocomplete: "off", spellcheck: false, onInput: p.onChange, onKeyDown: p.onKeyDown }),
    p.description ? e("small", null, p.description) : null),
  DropdownItem: (p) => {
    const options = p.rgOptions || [];
    const at = options.findIndex((o) => o.data === p.selectedOption);
    return e("label", { class: "field" },
      p.label ? e("span", { class: "label" }, p.label) : null,
      e("select", { value: String(at), disabled: !!p.disabled,
        onChange: (ev) => { const o = options[Number(ev.currentTarget.value)]; if (o && p.onChange) p.onChange(o); } },
        at < 0 ? e("option", { value: "-1", disabled: true }, p.strDefaultLabel || "Choose…") : null,
        options.map((o, i) => e("option", { key: i, value: String(i) }, o.label))),
      p.description ? e("small", null, p.description) : null);
  },
};

const provided = {
  DFL,
  SP_REACT: { Component, createElement, useEffect, useState, useRef },
  __DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit: {
    connect: () => ({ callable: (name) => (...args) => request(name, args), toaster: { toast() {} } }),
  },
};
const page = new Proxy(window, {
  get(target, key) {
    if (key in provided) return provided[key];
    const value = target[key];
    return typeof value === "function" ? value.bind(target) : value;
  },
});

function loadInterface() {
  return (function (window) {
/*INTERFACE*/
  })(page);
}

const CSS = `
:host { all: initial; }
.rory { box-sizing: border-box; height: 100%; overflow-y: auto; padding: 16px 16px 32px; color: #e8ebee; background: #12161c;
  font: 14px/1.4 "Motiva Sans", "Noto Sans", system-ui, sans-serif; }
.rory * { box-sizing: border-box; }
.rory .title { display: none; }
section { max-width: 640px; margin: 0 auto 18px; }
h2 { margin: 0 0 8px; font-size: 12px; font-weight: 600; letter-spacing: .04em; color: #9aa6b2; }
.row, .field { margin: 0 0 8px; }
.field { display: block; }
.label { display: block; margin-bottom: 4px; }
small { display: block; margin-top: 4px; font-size: 12px; color: #9aa6b2; }
button, input[type=text], input[type=password], select { width: 100%; min-height: 40px; padding: 8px 12px; border-radius: 4px;
  border: 1px solid #2b333d; background: #1d242d; color: inherit; font: inherit; text-align: center; }
input[type=text], input[type=password], select { text-align: left; background: #0c1014; }
button { cursor: pointer; }
button:hover:not(:disabled) { background: #28313c; }
button:disabled, select:disabled, input:disabled { opacity: .5; cursor: default; }
:focus-visible { outline: 2px solid #6aa0ff; outline-offset: 2px; }
.toggle { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 40px; cursor: pointer; }
input[role=switch] { appearance: none; flex: 0 0 auto; width: 44px; height: 24px; margin: 0; border-radius: 12px; background: #3a444f;
  cursor: pointer; position: relative; }
input[role=switch]::after { content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 9px;
  background: #e8ebee; }
input[role=switch]:checked { background: #3d7be0; }
input[role=switch]:checked::after { left: 23px; }
`;

// D-pad or stick moves, A presses, B goes back: enough to use the panel from the sofa.
function useController(root, close) {
  const held = {};
  const items = () => [...root.querySelectorAll("button, input, select")].filter((x) => !x.disabled && x.offsetParent !== null);
  function move(step) {
    const list = items();
    const next = list[Math.max(0, Math.min(list.length - 1, list.indexOf(root.activeElement) + step))];
    if (next) { next.focus(); next.scrollIntoView({ block: "nearest" }); }
  }
  function press(what) {
    const el = root.activeElement;
    if (what === "up") move(-1);
    else if (what === "down") move(1);
    else if (what === "a" && el) el.click();
    else if (what === "b") {
      const back = items().find((x) => x.tagName === "BUTTON" && x.textContent.startsWith("←"));
      if (back) back.click(); else if (close) close();
    } else if ((what === "left" || what === "right") && el && el.tagName === "SELECT") {
      el.selectedIndex = Math.max(0, Math.min(el.options.length - 1, el.selectedIndex + (what === "right" ? 1 : -1)));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
  const timer = setInterval(() => {
    const pad = root.host.isConnected && document.hasFocus() && [...navigator.getGamepads()].find(Boolean);
    if (!pad) return;
    const on = (i) => !!(pad.buttons[i] && pad.buttons[i].pressed);
    const now = { a: on(0), b: on(1), up: on(12) || pad.axes[1] < -0.6, down: on(13) || pad.axes[1] > 0.6,
      left: on(14), right: on(15) };
    for (const [key, down] of Object.entries(now)) {
      held[key] = down ? (held[key] || 0) + 1 : 0;
      if (held[key] === 1 || (held[key] > 8 && held[key] % 3 === 0 && key !== "a" && key !== "b")) press(key);
    }
  }, 50);
  return { press, release: () => clearInterval(timer) };
}

window.__rory = {
  // host: the element to fill; send: hands one message (a string) to Rory; close: optional
  // returns { press(what), stop() }; what: "up", "down", "left", "right", "a", "b"
  start(host, send, close) {
    sendToRory = send;
    const root = host.attachShadow({ mode: "open" });
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS);
    root.adoptedStyleSheets = [sheet];
    const box = document.createElement("div");
    box.className = "rory";
    root.append(box);
    const plugin = loadInterface()();
    lib.preact.render(plugin.content, box);
    const pad = useController(root, close);
    return { press: pad.press, stop() { pad.release(); plugin.onDismount(); lib.preact.render(null, box); } };
  },
  resolve(id, result) {
    const done = waiting[id];
    delete waiting[id];
    if (done) done(result);
  },
};
