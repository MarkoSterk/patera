// Carry the package version into imports: versioning only index.js leaves
// browsers free to reuse a previous release's cached input implementations.
const version = new URL(import.meta.url).search;
const [
  { default: TagsInput },
  { default: SummernoteEditor },
  { default: LatexInput },
  { default: SelectInput },
  { default: JsonInput },
] = await Promise.all([
  import(`./tagsInput.js${version}`),
  import(`./summernoteInput.js${version}`),
  import(`./latexInput.js${version}`),
  import(`./selectInput.js${version}`),
  import(`./jsonInput.js${version}`),
]);

customElements.define("tags-input", TagsInput);
customElements.define("summernote-editor", SummernoteEditor);
customElements.define("latex-input", LatexInput);
customElements.define("select-input", SelectInput);
customElements.define("json-input", JsonInput);
