# Italian translation maintenance

English pages are the source of truth. Italian pages live in `docs/it/` with the same relative path. Add only translated pages to the Italian navigation in `docs.json`; link to English pages explicitly when a translation is unavailable. The generated Sphinx API reference remains in English.

Use consistent technical terms: keep agent, orchestrator, workload, Job, Deployment, Service, capability, template, plugin, thread, process (or processo), and names from code and commands. Translate explanatory text and navigation labels. Preserve code behavior, MDX syntax and image paths; link to Italian pages where available.

`translation-sources.json` maps each translated page's relative path to the SHA-256 digest of the English source last reviewed. The translation workflow reports missing files and changed sources in the Actions job summary and annotations without failing the build. After reviewing and updating a translation, calculate the source digest with `shasum -a 256 docs/path/to/page.mdx` and update its entry. Add an entry when translating a new page; remove it when removing a translation. Review changes in the Mintlify preview, including navigation, links and language switching.
