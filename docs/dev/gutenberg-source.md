# Project Gutenberg release source (experimental)

This optional source is independent of Direct Download and Anna's Archive. It uses
the Gutendex public catalog API for discovery and fetches EPUBs from official
Project Gutenberg HTTPS URLs.

Enable Project Gutenberg in Settings, then choose it as a source for ebook searches.
It is disabled by default. This does not change any existing source, metadata
provider, mount, download destination, or library settings.

## Scope and limits

- EPUB only; no audiobooks, ISBN lookup, or paid titles.
- Catalog results must explicitly be marked public domain in the United States.
  Check whether the particular work and edition may be downloaded in your jurisdiction.
- The first Gutendex results page is shown; no bulk crawling.
- Gutendex's public endpoint is for trial usage. For long-term or heavy use, a
  self-hosted catalog is recommended by the Gutendex project; configurable
  catalog hosting is outside this initial proof of concept.
- Downloads are re-resolved and checked again at execution time. Redirects are
  restricted to the official Gutenberg HTTPS host and the same book's EPUB paths.
- Shelfmark's existing queue and post-processing are used; partial files are
  removed if downloads fail or are cancelled.

## Validation before deploying

Run the offline source tests with the repository's existing development
environment, then verify enabled/disabled settings, search and record retrieval,
download and cancellation with a disposable config and books volume. Do not
point a test container at your production Runtipi volumes.

The fork's main branch remains untouched. Do not deploy this experimental
branch until these checks pass.
