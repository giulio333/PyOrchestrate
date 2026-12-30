---
name: documentation
description: Use when writing, editing, translating, restyling or reviewing the PyOrchestrate documentation - a page under docs/ or its Italian version in docs/it/, a diagram or an image, a Mintlify component, snippet or CSS, a docstring, the Sphinx API reference artifact - and when the local preview shows stale, missing or 404 content.
---

# PyOrchestrate documentation

Two things, in one repo with the code:

- **The Mintlify site** in `docs/` — hand-written `.mdx` pages, deployed
  automatically via GitHub App on every push to `main`. The dashboard has the
  repo in monorepo mode with path `/docs`, so `docs.json` lives at
  `docs/docs.json` and every path in the navigation is relative to `docs/`
  (`learn/agents/index`, not `docs/learn/agents/index`).
- **The API Reference tab** — not written by hand. Sphinx reads the docstrings
  and emits a JSON artifact into `docs/sdk-artifacts/`, which Mintlify consumes
  through its *SDK reference* feature (`"sdk": {"format": "sphinx"}` in
  `docs.json`). The artifact is committed because Mintlify reads it from the
  repo; `docs/.mintignore` keeps it from being published as static content.

## Local preview

```bash
rm -rf docs/.mint          # see the cache note below — always
cd docs
npx mint dev               # http://localhost:3000
npx mint broken-links      # internal link check
```

Run it before pushing any documentation change.

> **Always clear `docs/.mint` before starting `mint dev`.** The dev server
> caches the previous build there and does not re-read everything from scratch
> — the Sphinx artifact in particular. Skip this and you keep seeing the old
> version and conclude your change had no effect: it has already happened both
> with the API reference pages and with the `/api/...` slugs after moving the
> `.rst` files. If a change "doesn't show up", suspect the cache before you
> suspect the configuration.

> **If the API Reference tab is empty locally, it is the CLI version, not the
> configuration.** `mint` >= 4.2.742 is required: with 4.2.507 the dev server
> did not render the SDK reference feature — the tab appeared in the bar but
> was empty and every `/api/...` returned 404. Note that `npx mint` prefers the
> globally installed binary and will **not** fetch the newer version by itself:
>
> ```bash
> npm install -g mint@latest    # then check: mint --version
> ```
>
> Do not touch `docs.json` chasing this symptom. The config is valid against
> the Mintlify schema (`mint validate` passes) and the artifact is read even
> though `sdk-artifacts/` is in `.mintignore`. Both verified.

> **`mint broken-links` reports every `/api/...` link as broken: false
> positives.** The checker only looks at pages backed by an `.mdx` file and
> knows nothing about the ones generated from the SDK artifact, so it keeps
> reporting them even with an up-to-date CLI and a dev server serving them at
> 200. Before "fixing" one of those links, try it at
> `http://localhost:3000/api/...`. The correct slugs are `/api/<rst-name>`, per
> `directory: "api"` in `docs.json`.

> **Two previews on one machine show each other's pages.** `mint dev` keeps what it
> builds in `~/.mintlify`, whatever the port and the checkout, so starting a second
> one changes the first. Give the second a copy of its own:
>
> ```bash
> mkdir -p <dir> && cp -R ~/.mintlify <dir>/.mintlify
> HOME=<dir> mint dev --port 3010    # from docs/, <dir> an absolute path
> ```

## Who a page is for

| Pages | Reader | What the page is |
| --- | --- | --- |
| `docs/advanced/` | Knows the framework, wants to know how it works inside | In depth: mechanisms, guarantees, edge cases, failure modes |
| Everything else, `docs/examples/advanced/` included | Sees PyOrchestrate for the first time | Short and clear |

A page for a new reader has these parts, in this order:

1. One or two sentences: what the thing is and when you need it.
2. The smallest example that runs, with what it prints or does.
3. The two or three things most readers do next, each with a short example.
4. Links: to the Advanced page for how it works, to `/api/...` for signatures.

- One page, one topic, about 800 words at most (`wc -w`, code included). When an
  edit takes a page over that, move the inner workings to `docs/advanced/` or split
  it. A page that is already over, or in another order, is not part of your change:
  say so in the report.
- Explain a term the first time it appears, or link to the page that does.
- Short sentences, present tense, "you". No marketing words.
- `cli/runtime-commands` and `cli/configuration` are looked up, not read. The parts
  above and the 800 words are not for them: one section per command or setting, with
  the command first.

## Two languages

English is the source, Italian follows it **in the same change**. What to do
depends on what exists:

| Case | Do |
| --- | --- |
| `docs/it/<path>` exists | Update it, then its digest in `docs/translation-sources.json` |
| New English page | Write both versions, both entries in `docs/docs.json`, and the digest |
| Old English page with no Italian version | Edit the English one only, and say in the report that the translation is missing |

`docs/TRANSLATIONS.md` has the terms that stay in English, the rules for code and
links, and the command that lists the missing pages. The digest is of the English
file, so compute it after your last edit to it, then run:

```bash
python3 scripts/check_doc_translations.py    # exits 0 even with warnings: read it
```

It knows only the pages in `translation-sources.json`: a page that was never
translated is not reported.

## Diagrams

Never draw with ASCII characters. Choose by what the reader has to see:

| To show | Use |
| --- | --- |
| Steps in time, messages between components, states, a hierarchy of classes | A ```` ```mermaid ```` block |
| A concept, an overview, a comparison | A Napkin image, in two versions |
| A tree of files | `<Tree>` with `<Tree.Folder>` and `<Tree.File>` |

When both of the first two fit, as with an overview of parts that talk to each other,
take Napkin on a page for new readers and Mermaid in `docs/advanced/`.

One idea for each diagram, about seven nodes at most, and the names the code uses.
Check every arrow against the code: a diagram is a claim like any sentence.

**Mermaid** takes the colours of the site, in light and dark, from `docs/style.css`,
which reads them from `docs/docs.json` through Mintlify's variables. Write the diagram
and set no colour. Leave `%%{init}%%` themes out: the local preview shows them,
Mintlify says it ignores them, and one set of colours cannot suit both themes. When
a colour means something, give the nodes a class with no `classDef`, `class A,B line`:
`docs/style.css` has `line` (green) and `waiting` (dashed border), and a new one goes
there. A `classDef` wins over the CSS and has one set of colours. `note for` in a class
diagram keeps Mermaid's own colours, which our CSS cannot override: write the note in
the text instead.

**Napkin** ([app.napkin.ai](https://app.napkin.ai)) has no connector: make the image
yourself in the browser, do not hand the work to the user.

1. Prepare the text and the file names. One line for each node, `Name: what it does`:
   the second half helps Napkin choose, and comes out of the picture at step 5.
2. Open Napkin with Claude in Chrome, the user's choice for this: in the browser pane of
   the desktop app each export opens a save window that only the user sees. If Chrome
   is not connected, ask them to connect it. If Napkin shows the sign-in page, ask
   them to sign in there, then go on: the rest is yours.
3. **Nuovo Napkin → Elementi visivi → Napkin vuoto**, never a document that is already
   there. Click the title and type it, then the text, with the `Return` key between
   lines: a line break inside typed text is lost. ("Incollando il mio testo" takes
   only a real paste.)
4. Put the pointer on the text and click the blue bolt beside it. Choose a layout
   under "Suggerimenti IA", then the style: the first two are the user's own brands,
   "PyOrchestrate · Chiaro" (light) and "PyOrchestrate · Scuro" (dark). Never a
   preset style. Take the dark one: it is the one you export. Step 7 puts the colours
   and the font of the site in the file.
5. Leave only names in the picture: click a title or a description twice, select all,
   delete. Then check the icons: Napkin picks some that mean something else. To change
   one, click it twice, press the last button of the small bar above it and search in
   English. Drag the drawing up to close the space the title left: the frame follows.
   Do it now, so that both versions have the changes.
6. Export **SVG**, once: the download button beside the visual, SVG, "Sfondo" off.
   Export the dark one; both files come from it (step 7). Ask before you download, naming
   the file. It lands in `~/Downloads`; in the browser pane of the desktop app a save
   window opens that only the user sees.
7. Make the light and the dark file from the export (next section), render both and
   check that every fact agrees with the code, then move them to `docs/images/` and add
   them to the page.

Until step 7 the page has no `<img>` for it: a missing file is a broken image on the
site. If Napkin cannot be reached, finish the rest and report the image as missing.

### From one export to two files

In a Napkin SVG the names are real `<text>` and a drawing has few colours, so colours,
words and font can be changed later in the file, without going back to Napkin.

- **Colours:** lines and names in ink, `#000000` or `#ffffff`, and only the icons in
  green, `#12873c` or `#3ecf6a`, light and dark. No fill but the page. Replace each
  `#rrggbb` of the export, once for each file: an icon is the group with an `ic_` id.
- **Font:** the export loads it from `fonts.napkin.ai`, which an image on the site cannot
  do. Put the woff2 in the `<style>` as a `data:` URI (the console's copy is in
  `frontend/node_modules/@fontsource-variable/host-grotesk/files/`). Change the family in
  both places: the `font:` of `style`, written `&quot;Name 700&quot;`, and `font-family`.
- **Centring:** Napkin centres a label by hand, `<tspan x="-half its width">`. Use
  `x="0" text-anchor="middle"`, or a new word or font sits off centre.
- The layout does not reflow, and icons and the hand-drawn line are paths: a longer name,
  a new box or another style means checking by eye, or going back to Napkin.
- Leave the "Made with Napkin" mark.

Files go in `docs/images/` as `<name>-light.svg` and `<name>-dark.svg` (the older
pictures are still `.png`):

```mdx
<img src="/images/<name>-light.svg" alt="What the picture says" className="block dark:hidden" />
<img src="/images/<name>-dark.svg" alt="What the picture says" className="hidden dark:block" />
```

**A picture has names in it (Job, Deployment, MCP server), the sentences are in the
page.** One pair then serves both languages, and it can be read on a phone, where a
sentence under an icon is too small. If a picture cannot do without a sentence, make an
Italian pair too, `<name>-it-light` and `<name>-it-dark`. The `alt` text says what the
picture shows, in the language of the page.

The pictures of the web console are not drawn: `npm run screenshots` in `frontend/`
takes them from a real orchestrator.

## Look and components

The site is minimal: text, code, a few pictures, much space. The colours are the ones
of the web console, at the top of the second part of `docs/style.css`, never new ones:
ink for text and links, green for the current page, icons, tips and the values in code,
red for warnings and keywords. What holds content has a thin line and no fill; grey is
for fields and chips. The one exception is the
blue and violet glow of the home hero (`.home-hero` in `docs/style.css`), taken from
the videos: a background only, nowhere else.

In a snippet, `focus={5}` shows the lines that matter and blurs the others until the
pointer is on it. Use it when the page has the whole program too.

- **At most two callouts on a page** (`<Note>`, `<Tip>`, `<Warning>`, `<Info>`), for
  what costs the reader time or data if missed. The rest is normal text. On a page
  that already has more, a new one takes the place of one that matters less.
- **Mintlify's components first**: `<Steps>`, `<Tabs>`, `<Card>`, `<Accordion>`,
  `<Tree>` cover most needs.
- **A component of ours** is for something Mintlify has not, used on two pages or
  more. It goes in `docs/snippets/<name>.jsx` and is imported with
  `import { Name } from "/snippets/<name>.jsx"`.
  - Named export only. React hooks are there without an import; npm packages need
    Mintlify's Enterprise plan.
  - Visible text comes in as props, so English and Italian share the component.
  - It works in light and dark, on a phone and with the keyboard.
- **A `.css` file anywhere in `docs/` applies to every page**, with no import. Keep
  to the one we have, `docs/style.css`, and select with `data-component-name`,
  `data-component-item` or a class of ours: Mintlify's own class names change.

Look at each page you changed in the preview, in both languages, in light and dark,
at the width of a phone too.

## Writing pages

- **Python snippets are tested.** `test/test_docs_snippets.py` checks every
  ` ```python ` block in `docs/` and the README: its `PyOrchestrate` imports
  resolve, a complete snippet (one that parses and imports from
  `PyOrchestrate`) passes mypy, and every keyword passed to a framework
  `Config(...)` is a real setting — an unknown one is silently stored and
  never read. Run `uv run pytest test/test_docs_snippets.py` after editing a
  snippet. A fragment continuing an earlier block may use that block's names;
  a module it forgot to import is still reported.
- **Pages are `.mdx`, never `.md`.** In `.md` Mintlify does not render
  components: `<Tip>`, `<Warning>` and `<Card>` come out as raw text or vanish
  entirely, and the problem only surfaces once deployed.
- **Every page has a `title` and a `description` in the frontmatter.** Mintlify
  shows the title as the heading of the page: do not repeat it with a `#`.
- **Links and images use absolute paths from the docs root, without the
  extension:** `/learn/agents/index`, not `./index.mdx` nor
  `../agents/index.md`.
- **Every page must be listed in `docs/docs.json`**, otherwise it exists but is
  unreachable from the navigation.
- When a page moves, add a `redirects` entry in `docs.json` instead of leaving
  the old URL dead.
- English everywhere, except in `docs/it/`.

## API reference

```bash
./scripts/build_api_reference.sh   # needs sphinx, run under Python 3.13
```

> **Always regenerate with the Python version in `.python-version` (3.13), the
> same one the workflow uses.** Autodoc also renders signatures inherited from
> the standard library, and those change between versions: generating with a
> different Python makes the artifact flip back and forth on every build —
> `enum.Enum`'s signature changed in 3.12 — and CI produces regeneration
> commits matching no docstring change at all. If the artifact diff shows
> signature changes you did not cause, you are on the wrong interpreter.
>
> **Even the patch release shows.** The workflow takes the latest 3.13; an
> older 3.13.x on your machine rewraps the docstrings autodoc inherits from
> builtins — `int.to_bytes` in `plugins.fjson` is the usual one. If that is the
> only change in a file, restore it with `git checkout` instead of committing
> it, or install a current 3.13.

> **Regenerate through `uv run`, not a bare `python`.** Sphinx and Pygments are
> pinned in the `dev` group and the workflow installs the same versions; a
> different Pygments re-escapes every code sample in the artifact (`&quot;`
> instead of `"`), so the diff touches files whose docstrings you never edited.

- `sphinx/conf.py` — configuration (autodoc + napoleon, Google-style
  docstrings).
- `sphinx/*.rst` — one file per section (`agent`, `orchestrator`, `plugins`,
  `utilities`, `base`, `cli`, `web`). **New modules go here** and into the
  toctree in `sphinx/index.rst`, or they never appear in the reference.
- The `.rst` files sit at the root of `sphinx/`, not in a subdirectory:
  Mintlify appends the internal path to `directory` from `docs.json` and you
  would get URLs like `/api/api/agent`.
- **The Sphinx build must stay at zero warnings.** If warnings appear after
  your change, your change introduced them. In particular do not add
  `Methods:` sections to docstrings, and put examples in ```` ```python ````
  fences.
- Narrative pages **link to the reference for signatures and parameters**
  (`/api/plugins`, `/api/agent`, …) instead of copying them. A hand-written
  signature in an `.mdx` is a second place it can drift from the code, and it
  is the mechanism that produced the phantom `OMemory` methods.

The artifact regenerates itself on `main` when the Python sources change, via
`.github/workflows/docs-api-reference.yml`. Locally it is a manual step after
editing docstrings — commit `docs/sdk-artifacts/` together with the docstring
change so the branch is self-consistent.

After every regeneration, restart `mint dev` with the cache cleared, per the
preview note above, or you keep looking at the previous reference.

## When the code changes

Documentation moves in the same change as the code — this is the rule stated in
`CLAUDE.md`, and this is the checklist for it:

1. Grep `docs/` for the class, method or CLI command you touched, and update
   every narrative page that covers it. Do not assume there is none.
2. If you renamed or removed something, grep `docs/` for the **old** name too:
   stale mentions and warnings that are no longer true, on pages otherwise
   unrelated to your change, are the usual leftovers.
3. Update the Italian version of each page you touched, and its digest: see
   [Two languages](#two-languages).
4. Docstrings updated → `./scripts/build_api_reference.sh` → commit
   `docs/sdk-artifacts/`.
5. New module → add it to a `.rst` in `sphinx/` and to `sphinx/index.rst`.
6. New page → add it to `docs/docs.json`, in both languages.
7. Add the user-visible change to `CHANGELOG.md` under `[Unreleased]`, marked
   **Breaking** when it breaks code a user already wrote. A change to the pages alone
   needs no entry.
8. Preview locally with the cache cleared before pushing.
