/**
 * <json-input>
 *   <textarea name="..."></textarea>
 *   <div data-error hidden></div>
 * </json-input>
 *
 * The textarea is an ordinary form field. The element only reports invalid
 * JSON; it never rewrites the text, because parsing rounds large numbers.
 */
export default class JsonInput extends HTMLElement {
  constructor() {
    super();

    this._control = null;
    this._error = null;
    this._pendingValue = null;
  }

  connectedCallback() {
    if (this._control) {
      return;
    }

    this._control = this.querySelector("textarea");
    this._error = this.querySelector("[data-error]");

    if (!this._control) {
      return;
    }

    if (this._pendingValue !== null) {
      this._control.value = this._pendingValue;
      this._pendingValue = null;
    }

    this._control.addEventListener("input", () => this.refresh());
    this._control.form?.addEventListener("reset", () => setTimeout(() => this.refresh()));
    this.refresh();
  }

  get value() {
    return this._control ? this._control.value : this._pendingValue || "";
  }

  set value(value) {
    const text = value === null || value === undefined ? "" : String(value);

    if (!this._control) {
      this._pendingValue = text;
      return;
    }

    this._control.value = text;
    this.refresh();
  }

  get name() {
    return this._control?.name || "";
  }

  focus(options) {
    this._control?.focus(options);
  }

  refresh() {
    let message = "";

    if (this._control.value.trim() !== "") {
      try {
        JSON.parse(this._control.value);
      } catch (error) {
        message = error.message;
      }
    }

    this._control.classList.toggle("is-invalid", message !== "");
    this._control.setAttribute("aria-invalid", String(message !== ""));

    if (this._error) {
      this._error.textContent = message;
      this._error.hidden = message === "";
    }
  }
}
