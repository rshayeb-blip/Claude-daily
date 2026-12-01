# Magazine cards

This repo is public, so magazine summaries are **sealed** (encrypted) before they are committed.
Only the GitHub build, which holds the `MAGAZINE_KEY` secret, can open them, and it ships them
only inside the password-encrypted page. Plain `*.json` files here are gitignored.

To add an issue: write the JSON (format below), then run
`python -m claude_daily seal-magazine path/to/issue.json` and commit the `.json.sealed` file.
Cards show in the app's **Magazines** filter for 60 days after the issue date.

```json
{
  "magazine": "Men's Health", "issue": "December 2026", "date": "2026-12-01",
  "url": "optional link to the issue",
  "stories": [{
    "title": "Card headline", "section": "optional",
    "summary": "2-3 sentences.",
    "key_points": ["specific", "specific", "specific"],
    "why_it_matters": "One sentence.",
    "details": "Optional longer write-up, paragraphs separated by \n\n.",
    "url": "optional"
  }]
}
```
