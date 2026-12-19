# What a chat costs (2026-12-19)

**Short answer:** the AI costs about $0.0005 per question. Google reviews cost up
to $0.11 per question once the free allowance is used, about 200 times more.

## Measured per question

Average of 8 first questions and 8 follow-ups, with real reviews and crowd data.

| Part | First question | Follow-up | Source |
|---|---|---|---|
| Gemma 4 31B answer | $0.00035 (2,294 tokens in, 162 out) | $0.00032 | cost reported by the API |
| Rewriting the follow-up | none | $0.00004 | cost reported by the API |
| Jev answer check | $0.00014 (3,236 tokens) | $0.00009 | measured tokens x $0.042 per million |
| **AI total** | **$0.0005** | **$0.0004** | |
| Google reviews, 5 venues, not cached | $0 to $0.11 | $0 to $0.11 | Google's price list |

Local search, re-ranking, the refusal gate and crowd forecasts have no per-question
charge. Server hosting is not included.

## Why Google dominates

Each question looks up reviews for 5 venues. One lookup is charged twice: Place
Details ($17 per 1,000, first 5,000 a month free) plus Atmosphere Data ($5 per
1,000, first 1,000 free). Finding the venue's ID is free.

Estimated monthly cost if nothing is cached (the worst case):

| Questions a month | AI | Google, 5 venues | Google, 2 venues |
|---|---|---|---|
| 200 | $0.10 | $0 | $0 |
| 1,000 | $0.50 | $20 | $5 |
| 10,000 | $5.00 | $1,010 | $350 |

Reviews are cached for one hour in each server process, so popular venues cost
less than this. The Spring service also looks up reviews for venue pages and shares
the same free allowance; those lookups are not counted here.

## What reviews add

In two runs of 16 answers each, 1 or 2 answers quoted a guest, and about half
reused a phrase from a review.

## Options

1. Look up reviews only for the top 2 venues. Cuts the Google cost by at least 60%.
2. Look them up only when someone opens a venue card. Removes them from chat.
3. Set a daily quota in Google Cloud, whichever option is chosen.

Shortening reviews to 300 characters (done as part of the prompt injection fix) cut
the answer cost by 23% on first questions, from $0.00045.

## Tracking it

`/metrics` now reports `chat_cost_usd_total`, `chat_tokens_total`,
`jev_input_tokens_total` and `google_places_requests_total`. Only the `details`
kind of Google request is charged.

## Limits

Small sample. Model prices vary by provider and change. The Jev price comes from
third-party pages, not TypeSafe's own. Google prices are from
https://developers.google.com/maps/billing-and-pricing/pricing on the date above.
