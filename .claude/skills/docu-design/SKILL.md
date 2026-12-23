---
name: "docu-design"
description: "Use for any documentation or presentation output: slide decks, technical reports, design reviews, user guides, READMEs, datasheets, HTML documentation pages, Word/PDF documents, and the figures, tables and diagrams inside them. The default output is a slide deck unless another format is named. Enforces a formal house style: white background, navy blue titles and labels (brand blue on slides), gray explanatory text, professional wording, and concise bullet points in short lines, written as a lazy engineer explains: the fewest words that still say what to do."
---

# Formal Documentation Standard

Produce documentation that reads as if a senior engineer or technical lead wrote it for a design review: clean, structured, restrained and precise. The same standard applies to slides, documents, web pages and figures.

**Default format: slides.** When the user asks for documentation (a report, design review, summary, progress update or other write-up) without naming a format, deliver it as a slide deck in Google Slides (section 8). Produce a document, web page or other format only when the user names it, or when the file's format is fixed by its place (a `README.md`, a user guide kept in a repository).

## 1. Color System

Use this palette in every medium (PPTX, DOCX, PDF, HTML/CSS, Markdown with styling, Marp, matplotlib, diagrams). Use no other colors except the accent rules below.

| Role | Color | Hex | Use for |
|---|---|---|---|
| Background | White | `#FFFFFF` | Every page, slide, figure and table body |
| Titles | Navy blue | `#1B365D` | Document, slide, chapter and section titles |
| Labels | Navy blue | `#1B365D` | Table headers, axis titles, field names, lead-in terms of bullets, callout headings |
| Explanatory text | Dark gray | `#333333` | Body paragraphs, bullet text, table cells, descriptions |
| Secondary text | Slate gray | `#5A6577` | Footnotes, footers, page numbers, metadata, units in tables |
| Lines and borders | Light slate | `#D0D7DE` | Table borders, dividers, chart gridlines |
| Emphasis rule | Navy blue | `#1B365D` | Title underline, the rule under a table header row, one key divider per page |
| Alternate row | Off-white | `#F6F8FA` | Zebra striping in tables only |

- **Background is always plain white.** No dark themes, gradients, textures, watermarks or decorative shapes.
- **Navy marks structure; gray carries explanation.** Titles and labels tell the reader where they are; gray text tells them what it means. Never set body paragraphs in navy, and never set titles in gray.
- **Slide decks use brand blue in place of navy.** On slides, the blue of the Embedded Silicon logo, `#3381FA`, takes every role this table gives to navy (titles, labels, emphasis rules, the primary series of a chart, the outline and text of a diagram box), to match the template deck (section 8). Its contrast on white is 3.71:1, which suffices only for large text: set blue text at 14 pt bold or larger, and set smaller labels (axis titles, field names) in bold dark gray `#333333`. Documents, web pages and figures outside slides keep navy.
- **Charts:** navy for the primary data series, slate and lighter navy tints (`#4A6A94`, `#8FA6C4`) for secondary ones. Use one restrained accent (e.g. muted red `#A33A3A`) only to flag a violation, failure or the single value the reader must notice.
- **Contrast:** all text colors in the table pass WCAG AA on white; brand blue passes it for large text only. Do not use lighter grays for text.

## 2. Typography

- **Fonts:** `Google Sans` throughout, in every medium (slides, documents, web pages, figures); fall back to `Arial` only where Google Sans cannot be loaded, and say so. Monospace (`Consolas`, `JetBrains Mono`, `Menlo`) only for code, commands, file paths and netlists.
- **Hierarchy (slides):** Google Sans throughout; title 24–28 pt bold brand blue; section or column header 14–16 pt bold brand blue; body 12–14 pt regular gray; footers and footnotes 10–11 pt slate.
- **Hierarchy (documents and web pages):** H1 20–24 pt bold navy; H2 16–18 pt bold navy; H3 13–14 pt bold navy; body 10.5–11 pt (16 px on web) gray, line height 1.4–1.5; footnotes 9–10 pt slate.
- **Emphasis:** bold for defined terms and labels; italics sparingly for variables and titles of external works. No underlining except links, no all-caps paragraphs, no colored body text.

## 3. Writing Standard

- **Register:** objective, third-person or imperative, formal technical English. State facts, decisions and results; avoid opinion unless it is a labeled recommendation.
- **No filler or marketing language.** Remove throat-clearing ("In this section we will…"), hype adjectives (*seamless, powerful, cutting-edge, revolutionary, effortless, robust* without evidence) and rhetorical questions.
- **Precise and quantified.** Prefer "Phase noise is −112 dBc/Hz at 1 MHz offset" to "phase noise is very good". Give units with every number, use SI prefixes correctly, and keep significant figures consistent.
- **Titles are formal noun phrases or result statements** that name the exact subject.
  - Weak: *"Making the PLL Even Better"*, *"Let's Talk Layout"*
  - Strong: *"Loop-Filter Redesign for 2 MHz Bandwidth"*, *"Layout Parasitics Reduce VCO Tuning Range by 8 %"*
- **Lead with the conclusion.** Each section or slide opens with the main point; supporting detail follows.
- **Consistent terminology.** Define each term and acronym at first use, then use exactly the same word every time.
- **Active voice and short sentences** (aim for under 25 words). One idea per sentence.
- **Lazy-engineer lines.** Explain as an engineer who writes the fewest words that still get the job done. This is the default for slides, user guides and how-to steps.
  - One short line per point: 10 words or fewer on slides. Fragments are fine; drop articles and connecting prose.
  - Show the command, the file name or the folder instead of a sentence about it.
  - Say what to do and where, in the order it is done. Skip what the reader does not need for the next step.
  - Short is not casual: no slang, jokes or exclamation marks; numbers keep their units; terms stay consistent.
  - Weak: *"The tool should always be started from the top-level directory of the work area."*
  - Strong: *"Start at the top of the work area. Always."*

## 4. Bullet Points

Use bullets when the content is a set of parallel items: components, steps, findings, requirements, options. Use prose when the content is an argument or a causal explanation that needs connecting words.

- **Lead-in label, then explanation:** start bullets that describe items with a bold navy term (brand blue on slides) and a colon, followed by gray text.
  - **Loop filter:** third-order passive, 2 MHz bandwidth, 60° phase margin.
- **Parallel grammar:** all bullets in a list start the same way (all nouns, or all imperative verbs).
- **Length:** at most about 15 words per bullet on slides, 2 lines in documents; at most 5–6 bullets per group; at most 2 levels of nesting.
- **Numbered lists** only for ordered procedures or ranked items.
- **No terminal periods** on fragment bullets; use periods when bullets are full sentences. Be consistent within a list.

## 5. Layout

- **Whitespace:** leave at least 30 % of each slide empty; use generous margins (≥ 2 cm on pages) and spacing between sections.
- **Grid alignment:** left-align text; align titles, text blocks, tables and figures to the same left and top margins. Center only title-slide elements if at all.
- **One message per slide or figure.** Split dense content rather than shrinking the font.
- **Purposeful visuals only:** include a table, chart or diagram only when it explains architecture, data, a flow or a comparison better than text.
- **Plain boxes, no blue fill.** A box in a diagram, flow or callout is a plain box: white fill, a navy outline (brand blue on slides, 1 to 1.5 pt) and navy or brand-blue text. Do not fill a box with navy or brand blue and do not set white text on a blue fill. A secondary or neutral box takes a light-slate outline and gray text, on white or off-white. Tell box kinds apart by outline, label or position, not by fill.
- **No captions on figures and tables.** Do not write a caption below or above a figure or table, and do not number them ("Figure 1.", "Table 2."). The slide title or the heading above says what the figure or table shows; the text refers to it by that name or by its position ("the diagram above").

## 6. Standard Structures

**Slides**

Deck order: title slide, contents slide, the sections (each opened by a copy of the contents slide), summary slide, closing slide.

1. **Title slide:** left-aligned brand-blue title (32–36 pt), gray subtitle, slate metadata (author, date, version), thin brand-blue rule.
2. **Content slide:** brand-blue title top-left, thin brand-blue divider, one- or two-column bullets or a table, slate footer with page number.
3. **Comparison or specification table:** bold brand-blue header text (14 pt or larger) on white with a 1.5 px brand-blue rule beneath, alternating white and `#F6F8FA` rows, gray cell text, 1 px light-slate borders, units in the header or a slate unit column.
4. **Results slide:** one figure with a brand-blue title stating the result, no caption, and at most three gray bullets interpreting it.
5. **Contents slide:** the second slide, titled "Contents": the sections of the deck as one bullet each (at most seven), in gray body text.
6. **Section opener:** every section starts with a copy of the contents slide in which the bullet of that section is highlighted (bold brand blue); the other bullets stay gray. The first opener follows the contents slide directly.
7. **Summary slide:** the last slide before the closing slide, never at the front: three to six bullets with the main results and the decisions needed.
8. **Closing slide:** laid out as the title slide: brand-blue "Thank You", brand-blue rule, gray "Questions and Discussion".

**Documents (reports, design reviews, user guides)**
1. **Title block:** navy title, gray subtitle, slate metadata line (author, date, version, status).
2. **Summary:** 3–5 bullets or one short paragraph with the purpose, the main results and the decisions needed.
3. **Body sections:** numbered navy headings (1, 1.1, 1.1.1); gray prose and bullets; figures and tables without caption or number, introduced by the heading or the sentence before them, which states the conditions (corner, temperature, supply).
4. **Conclusions and next steps:** bullets with owners or conditions where relevant.
5. **References and appendices:** consistent citation format; appendices for derivations, raw data and long tables.

**READMEs and Markdown** (colors cannot be set): apply the structure and writing rules; use `#`/`##` headings, bold lead-in labels, tables for specifications, fenced code blocks for commands. Use the colors as soon as the Markdown is rendered to HTML or PDF.

## 7. Prohibited Elements

- Emojis, icons used as decoration, glowing or gradient badges, glassmorphism, drop shadows, 3D effects, clip art and stock illustrations.
- Boxes filled with navy or brand blue, and white text on a blue fill.
- Dark or colored slide backgrounds, colored body text, more than one accent color.
- Exclamation marks, rhetorical questions, casual or conversational phrasing.
- Figure and table captions and numbering ("Figure 1.", "Table 2.").
- Unlabeled axes, numbers without units.

## 8. Slide Delivery: Google Slides

Slide decks are built as native Google Slides presentations, not as PPTX, HTML or Marp files, unless the user names another format for that deck.

- **Destination folder:** `My Drive / chip development group / progress reports (EJ)` in the user's Google Drive. Every new deck is stored there.
- **Connector:** only the `claude.ai Google Slides` connector is used; the Google Drive connector is not. On a new device it is signed in once with `/mcp`.
- **Creating the deck:** the Slides connector reads and updates an existing presentation only; it cannot create one or place it in a folder. Ask the user for the link of the deck to work in: a copy of the template deck (File > Make a copy) placed in the destination folder, or an existing deck to extend. Do not fall back to another format without asking.
- **Template deck:** `https://docs.google.com/presentation/d/1KIUclOKPJl5DDHIgGqHq5HmiWUdCzAlV9Ul2K-6iZoI` ("Template") defines the look of every deck: a title slide, a content slide and a closing slide, with the logo on the title and closing slides. Never build a deck in the template itself; change it only when the user asks for a change to the template.
- **Building the slides:** use `update_presentation` (batchUpdate requests) on that presentation ID. In a copy of the template, keep the title and closing slides and replace their text; make each bullet slide, the contents slide and every section opener with `duplicateObject` on the content slide, then replace its text (for an opener, style the bullet of its section bold brand blue). For a slide the content slide does not fit (table, figure, two columns), use `createSlide` with the `BLANK` layout, then text boxes, lines and tables placed explicitly at the template geometry, so that the house style is set by the requests and not by the deck's theme.
- **Template geometry (10 in × 5.625 in page):** left and right margins 0.5 in. Text boxes start at x = 0.4 in and are 9.2 in wide (the 0.1 in inset puts the text on the margin); rules run from x = 0.5 in to 9.5 in.
  - Title and closing slides: title 36 pt bold brand blue in a box from y = 1.35 in to 2.55 in, bottom-anchored; 1.5 pt brand-blue rule at y = 2.70 in; subtitle 18 pt gray at y = 2.85 in; metadata 12 pt slate at y = 3.40 in; logo at the bottom-right margins.
  - Content slide: title 24 pt bold brand blue in a box from y = 0.35 in to 0.95 in, bottom-anchored; 1 pt brand-blue rule at y = 1.00 in; body 14 pt from y = 1.15 in to 4.75 in; footer 10 pt slate at y = 5.10 in.
  - Bullets: `indentFirstLine` 8 pt, `indentStart` 20 pt, line spacing 115 %, `spaceAbove` 6 pt.
- **Page numbers:** the connector cannot insert an automatic slide number. Write the number as slate 10 pt text at the right end of the footer, and renumber after any reordering.
- **House style in the API:** set `fontFamily` to `Google Sans` on every text run and table cell (the template deck's own text may still be Arial, so the font is set by the requests). Colors are given as RGB fractions: brand blue `#3381FA` = (0.2, 0.506, 0.98), which replaces navy on slides (section 1), dark gray `#333333` = (0.2, 0.2, 0.2), slate `#5A6577` = (0.353, 0.396, 0.467), light slate `#D0D7DE` = (0.816, 0.843, 0.871), off-white `#F6F8FA` = (0.965, 0.973, 0.980). Set the page background to white. Sections 1 to 7 apply unchanged.
- **Content:** a deck carries only content the engineer supplies or approves for it. Numbers from simulations, layouts and sign-off runs are the engineer's, in the engineer's words; no excerpt of an NDA-protected file (rule values, model parameters, tool reports) goes into a slide.
- **Figures:** `createImage` accepts only a publicly reachable URL. Never upload design data, simulation results or layouts to a public host to satisfy this. Draw diagrams with native shapes and lines, put data in native tables, and for a plot that must be an image, ask the user how to supply it.
- **Verification:** read back each slide with `read_slide_page_thumbnail` and inspect it for alignment, overflow and contrast before reporting the deck as complete.
- **Hand-over:** report the presentation link and the folder it is in.

## 9. Final Check

Before delivering, verify:
- [ ] Background white; titles and labels navy `#1B365D` (brand blue `#3381FA` on slides, 14 pt bold or larger); explanatory text gray `#333333`; footers and footnotes slate `#5A6577`; font Google Sans.
- [ ] Every title is a formal noun phrase or result statement.
- [ ] No filler, hype words or emojis; terminology consistent; acronyms defined.
- [ ] Bullets parallel, concise, with bold lead-in labels where they describe items.
- [ ] No blue-filled boxes: every box plain, with a blue outline and blue text.
- [ ] No figure or table captions or numbers; every axis labeled, with units.
- [ ] Rendered output inspected (screenshot or PDF page) for alignment, overflow and contrast.
- [ ] Slide decks: contents slide after the title, a contents copy with the highlighted bullet at the start of every section, summary slide last before the closing slide.
- [ ] Slide decks: built in Google Slides, stored in `My Drive / chip development group / progress reports (EJ)`, thumbnails inspected, link reported.
