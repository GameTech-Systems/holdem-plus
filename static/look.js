// The visitor's display settings: the look, the table picture, the text size and a four-colour deck. Every page loads
// this in its <head>, before anything is drawn, and has a <look-settings> element in its top bar for the controls.
//
// The choices are attributes on <html>, which tokens.css and the pages' styles read. They change what is drawn and
// nothing else, so they work in the middle of a hand. They are kept in this browser and shared by the four pages.
// Until a look has been chosen, each page starts with its own: Felt at the table, Daylight on the pages for reading.
(() => {
  "use strict";
  const KEY = "holdemplus.look";
  const SETTINGS = {
    look: { label: "Look", start: document.documentElement.dataset.look || "daylight",
      choices: { felt: "Felt", daylight: "Daylight", night: "Night" } },
    table: { label: "Table picture", start: "small", choices: { large: "Large", small: "Small", off: "Off" } },
    text: { label: "Text size", start: "normal", choices: { normal: "Normal", large: "Large", largest: "Largest" } },
    cards: { label: "Playing cards", start: "two", choices: { two: "Two colours", four: "Four colours" } },
  };

  // Reading window.localStorage can itself throw, when the browser blocks site data: the choice then lasts as long
  // as the page.
  function saved() {
    try {
      const kept = JSON.parse(window.localStorage.getItem(KEY));
      return kept && typeof kept === "object" ? kept : {};
    } catch (e) {
      return {};
    }
  }

  let chosen = saved();

  const value = (name) => (Object.hasOwn(SETTINGS[name].choices, chosen[name]) ? chosen[name] : SETTINGS[name].start);

  function apply() {
    for (const name of Object.keys(SETTINGS)) document.documentElement.dataset[name] = value(name);
    for (const button of document.querySelectorAll("look-settings button[data-setting]")) {
      button.setAttribute("aria-pressed", String(value(button.dataset.setting) === button.value));
    }
  }

  function choose(name, choice) {
    chosen = { ...chosen, ...saved(), [name]: choice };
    try {
      window.localStorage.setItem(KEY, JSON.stringify(chosen));
    } catch (e) { /* not kept */ }
    apply();
  }

  function make(tag, props, ...children) {
    const el = Object.assign(document.createElement(tag), props);
    el.append(...children);
    return el;
  }

  function choices(name) {
    const { label, choices: options } = SETTINGS[name];
    const group = make("div", { className: "segments" });
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", label);
    for (const [key, text] of Object.entries(options)) {
      const button = make("button", { type: "button", value: key, textContent: text });
      button.dataset.setting = name;
      button.addEventListener("click", () => choose(name, key));
      group.append(button);
    }
    return group;
  }

  // The looks are always in sight; the rest is behind "Display". Only the table page has a table and playing cards.
  class LookSettings extends HTMLElement {
    connectedCallback() {
      if (this.firstChild) return;
      const names = document.documentElement.dataset.page === "table" ? ["table", "text", "cards"] : ["text"];
      const more = make("details", { className: "display" },
        make("summary", { textContent: "Display" }),
        make("div", { className: "display-panel" }, ...names.map((name) =>
          make("div", {}, make("p", { textContent: SETTINGS[name].label }), choices(name)))));
      document.addEventListener("click", (e) => { if (!more.contains(e.target)) more.open = false; });
      this.addEventListener("keydown", (e) => {
        if (e.key !== "Escape" || !more.open) return;
        more.open = false;
        more.firstChild.focus();
      });
      this.append(choices("look"), more);
      apply();
    }
  }

  apply();
  customElements.define("look-settings", LookSettings);
  // Changed in another tab.
  window.addEventListener("storage", (e) => {
    if (e.key !== KEY && e.key !== null) return;
    chosen = saved();
    apply();
  });
})();
