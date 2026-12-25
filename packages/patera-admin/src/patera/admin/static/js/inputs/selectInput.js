// Requests under way, so the create and update form share one.
const pending = new Map();

/** Reads [value, label] pairs from a JSON object or a list of pairs. */
async function fetchOptions(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" } });

  if (!response.ok) {
    throw new Error(`${url} answered ${response.status}`);
  }

  const data = await response.json();
  const pairs = Array.isArray(data) ? data : data && typeof data === "object" ? Object.entries(data) : null;

  if (!pairs || !pairs.every((pair) => Array.isArray(pair) && pair.length === 2)) {
    throw new Error(`${url} did not answer with an object or a list of pairs`);
  }

  return pairs.map(([value, label]) => [String(value ?? ""), String(label)]);
}

function loadOptions(url) {
  if (!pending.has(url)) {
    pending.set(url, fetchOptions(url).finally(() => pending.delete(url)));
  }

  return pending.get(url);
}

/**
 * <select-input data-options-url="..." data-value="..." data-placeholder="...">
 *   <select name="..."></select>
 *   <div data-error hidden>...</div>
 * </select-input>
 *
 * The options are read whenever the form opens (Admin resets a form then).
 * Until they are there, and if they cannot be loaded, the select is disabled:
 * a disabled field is not submitted, so an update keeps the stored value.
 */
export default class SelectInput extends HTMLElement {
  constructor() {
    super();

    this._select = null;
    this._error = null;
    this._disabled = false;
    this._loaded = false;
    this._run = 0;
    this._value = "";
  }

  connectedCallback() {
    if (this._select) {
      return;
    }

    this._select = this.querySelector("select");
    this._error = this.querySelector("[data-error]");

    if (!this._select) {
      return;
    }

    this._disabled = this._select.disabled;
    this._select.disabled = true;
    this._select.addEventListener("change", () => {
      this._value = this._select.value;
    });
    this._select.form?.addEventListener("reset", () => {
      this._value = this.dataset.value ?? "";
      this.load();
    });
  }

  get value() {
    return this._value;
  }

  set value(value) {
    this._value = value === null || value === undefined ? "" : String(value);

    if (this._loaded) {
      this.#choose();
    }
  }

  get name() {
    return this._select?.name || "";
  }

  focus(options) {
    this._select?.focus(options);
  }

  async load() {
    const run = ++this._run;

    this._loaded = false;
    this._select.disabled = true;
    this._select.replaceChildren();
    this._error?.setAttribute("hidden", "");

    try {
      const options = await loadOptions(this.dataset.optionsUrl);

      if (run !== this._run) {
        return;
      }

      if (!options.some(([value]) => value === "")) {
        options.unshift(["", this.dataset.placeholder ?? ""]);
      }

      this._select.replaceChildren(...options.map(([value, label]) => new Option(label, value)));
      this._loaded = true;
      this._select.disabled = this._disabled;
      this.#choose();
    } catch (error) {
      if (run !== this._run) {
        return;
      }

      console.error(error);
      this._error?.removeAttribute("hidden");
    }
  }

  /** Selects the value, adding a choice for one that is not in the list. */
  #choose() {
    const known = [...this._select.options].some((option) => option.value === this._value);

    if (!known) {
      this._select.add(new Option(this._value, this._value));
    }

    this._select.value = this._value;
  }
}
