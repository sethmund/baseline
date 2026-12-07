# Disease reference notes

One file per disease, named by its id (the same id as in config/baseline.json): `vibriosis.md` becomes
endemicity.org/disease/vibriosis/. Edit freely; the site rebuilds on push.

The top lines, up to the first blank line, are settings:

- `name:` the page title, when it should differ from the short name on the cards
- `cdc:` link to the CDC disease page
- `case_definition:` link to the CDC/CSTE case definition
- `news:` news-feed pathogen labels that pull stories onto the page (from config/news.json), comma-separated
- `news_words:` extra words matched at the start of a word in headlines, comma-separated
- `map:` an https link to a map page, embedded on the disease page with a link to open it full size
- `map_hint:` one line shown above the map, such as how to use it
- `map_source:` where the map's data comes from, shown under it; `[label](https://...)` makes a link

After that, each `## Heading` is a section. Plain lines are paragraphs, `- ` lines are bullets, and `*text*`
is italic.
