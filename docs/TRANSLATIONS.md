# Italian translation maintenance

English pages are the source of truth. Italian pages live in `docs/it/` with the same relative path. Every page is meant to exist in both languages, Advanced included; only the generated Sphinx API reference stays in English. A new English page is translated in the change that adds it. Until the pages that are still missing are translated, add only translated pages to the Italian navigation in `docs.json`, and link to the English page where there is no Italian one.

To list the pages without an Italian version, which the workflow does not report:

```bash
cd docs && find . -name '*.mdx' -not -path './it/*' | while read -r page; do [ -f "it/$page" ] || echo "$page"; done
```

Use consistent technical terms: keep agent, orchestrator, workload, Job, Deployment, Service, capability, template, plugin, thread, process (or processo), and names from code and commands. Translate explanatory text and navigation labels. Keep code blocks identical to the English ones, comments included; in a Mermaid block translate the labels that are phrases, not the names from the code. Preserve MDX syntax and image paths, except for an image that has an Italian version (`-it-light`, `-it-dark`). Link to Italian pages where available: a translated heading changes its anchor (`#run-a-job-again` becomes `#rieseguire-un-job`). When a page gains its translation, find the links to the English one in `docs/it/` and point them to it.

`translation-sources.json` maps each translated page's relative path to the SHA-256 digest of the English source last reviewed. The translation workflow reports missing files and changed sources in the Actions job summary and annotations without failing the build. After reviewing and updating a translation, and after the last edit to the English page, calculate the source digest with `shasum -a 256 docs/path/to/page.mdx` and update its entry. Add an entry when translating a new page; remove it when removing a translation. Review changes in the Mintlify preview, including navigation, links and language switching.
