# Magazine cards

Drop one JSON file per magazine issue here (e.g. `2026-12-mens-health.json`). Each story becomes a card in the app's **Magazines** filter for 60 days after the issue date.

```json
{
  "magazine": "Men's Health",
  "issue": "December 2026",
  "date": "2026-12-01",
  "url": "optional link to the issue",
  "stories": [
    {
      "title": "Card headline",
      "section": "optional, e.g. Nutrition",
      "summary": "2-3 sentences.",
      "key_points": ["specific point", "specific point", "specific point"],
      "why_it_matters": "One sentence.",
      "details": "Optional longer write-up (a few short paragraphs, \n\n between them).",
      "url": "optional link to the article"
    }
  ]
}
```

Note: this repo is public, so anything here is visible to anyone. Write summaries in your own words, never copied article text.
