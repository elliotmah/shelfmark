# Independent Direct Download catalogues

This draft addresses the search dependency described in upstream issue #1881. It reuses the existing opt-in LibGen catalogue and download handler.

- Enable Direct Download and **Libgen Search** and configure an existing LibGen mirror in Settings. Anna's Archive and OceanofPDF are not prerequisites.
- Each enabled catalogue receives its own share of the search deadline. A failed catalogue does not suppress another catalogue's results or successful empty response.
- Results keep provider-qualified IDs; exact matching file hashes are deduplicated in registry order and alternative provenance is retained. Selection still uses the preferred record's existing download flow.
- Legacy unqualified Anna's Archive IDs and standalone LibGen tasks retain their existing routing.
- Z-Library remains download-only. No verified authorized independent catalogue interface was found, so no undocumented search endpoint or access-control bypass is added.

The tests use fictional records and mocked responses; no live book files are fetched. Use the application only for material you have permission to obtain. The fork's production deployment is not part of this change.
