# Okeechobee Tournament Intelligence

**A decision-support system for competitive bass fishing, built as a personal side project.**

I fish bass tournaments on Lake Okeechobee, Florida, as a co-angler. I built this system to
turn scattered, inconsistent public tournament information into disciplined, evidence-based
decisions on tournament day, and to learn from every event I fish.

---

## Executive summary

| | |
|---|---|
| **Problem** | Tournament knowledge is scattered across trail websites, articles and word of mouth. It is anecdotal, unstructured and full of survivorship bias: people hear what the winner threw, not what failed. |
| **Constraint** | A co-angler fishes from the back of someone else's boat. I don't choose the water, the route or the timing. My controllable decisions are what I tie on, how I prepare, and how I adapt. |
| **Solution** | A governed database of public tournament results and reports, joined to weather, lake and water data, with an analytics layer that turns it into a game plan for a specific date and conditions. |
| **Differentiator** | Data integrity and statistical honesty. Every value keeps its source. Unknowns stay unknown. A pattern only counts if it survives a correction for testing many ideas at once. |
| **Status** | Working and in personal use. Conditions and phone pages refresh daily on a scheduled task; new results come in through a weekly review run. Built at zero cost on open data and free tools. |

## Why I built it

**1. Back-seat anglers have no decision tool.** Most fishing apps are built for the boat owner
who picks the spot. A co-angler faces a narrower problem: given water someone else chooses,
which baits give me the best chance? Nobody had framed the question that way, so I did.

**2. Folklore beats data on the dock.** Tournament advice is driven by the most recent win
and the loudest story. I wanted to replace "what worked last week" with "what has worked
across every comparable event, and how sure are we?"

**3. Small samples mislead.** A lake has a limited number of tournaments a year, each with
different weather, water and field sizes. It is easy to find a pattern that is really noise.
I wanted a tool that says so when the evidence is thin, instead of manufacturing confidence.

**4. I wanted a compounding asset.** Every tournament fished, debriefed and recorded makes
the next decision better. A notebook doesn't compound; a structured database does.

## What I built

### The data asset

| Dataset | Scale |
|---|---|
| Tournament records (results, schedules, formats) | 192 events across 35 trails and clubs, 2014 to the 2027 schedule |
| Finishing positions | 1,430 standings rows |
| Winning baits and patterns reported by anglers | 657 reports |
| Sources tracked, each value linked to one | 327 |
| Weather history | 236,000+ hourly and 9,800+ daily records, back to 2000 |
| Lake level, inflows and outflows | 7,900+ daily levels; 39,000+ flow readings |
| Water temperature and grass conditions from satellite and survey data | 7,000+ readings |

The tournament data and my personal fishing logs stay private and are not in this
repository. The code, tests and documentation are.

### The product

- **Game plan for a date.** Enter a tournament date and the expected conditions. The system
  returns a ranked back-seat bait lineup, the weight likely to win and to cash, the expected
  shape of the day, sun and moon timing, spawn stage, likely areas and launch runs, and the
  most similar past tournaments.
- **Conditions engine.** Joins each historical tournament to its actual weather, front cycle,
  wind, water temperature, lake level and inflows, so like is compared with like.
- **"What holds up" analysis.** Tests which bait-and-condition relationships are real, with
  a multiple-testing correction.
- **Back-testing.** Checks how the recommendations would have performed on past tournaments
  they did not see.
- **On-the-water mode.** A phone page that works with no signal, logs bites and keepers in
  real time, and converts the day into a structured debrief.
- **Weekly intelligence report.** A weekly run ingests new results, validates them and
  summarizes what changed.

## How it works: design principles

These principles carry the project. Each one comes from a mistake I've seen in sports
analytics and in business reporting.

1. **Provenance on every value.** Each number links to its source and import batch, so any
   claim can be audited back to where it came from.
2. **Unknown is not zero.** Missing data stays missing and is shown as "unknown". The system
   never fills a gap with a guess.
3. **Conflicts are surfaced, not overwritten.** When two sources disagree, both are kept and
   the conflict is flagged for review.
4. **No apples-to-oranges pooling.** One-day and multi-day events, and team and individual
   formats, are analyzed separately because their winning weights aren't comparable.
5. **Evidence tiers stay separate.** Confirmed tournament results, angler-reported patterns,
   my own observations and AI-generated recommendations are labeled and never blended.
6. **Statistical discipline.** Permutation tests with a Benjamini-Hochberg correction for
   false discoveries. No causal claims from small samples.
7. **Ethical sourcing.** Public, authorized sources only. The system honors robots.txt and
   never bypasses access controls.

## The most valuable finding: knowing what you don't know

I ran 197 statistical tests of bait-versus-condition relationships (for example, "does a
bladed jig win more often when the lake is rising?"). Fifteen looked significant on their
own, but about ten would be expected by pure chance. **After correcting for the number of
tests, none held up.**

That isn't a failure of the project; it is the point of it. Many "rules" anglers repeat
can't be separated from noise with the data that exists. The practical result:

- I rely on what is **consistently** reported across many events, such as the baits that
  keep showing up in winning bags, rather than on condition-specific folklore.
- I weight my **own logged results** more heavily over time, because that is data I control.
- When the evidence is thin, the tool says so, and I decide with that in mind.

The same discipline applies in business: a dashboard that surfaces fifteen "insights" from
197 cuts of the data is mostly reporting noise.

## How I will leverage it

**On the water (near term)**

- **Pre-tournament planning.** A game plan for every event on my schedule: bait lineup,
  weight targets and expectations for the day, built from comparable past events.
- **A closed feedback loop.** Log bites and keepers during the day, debrief afterwards, and
  feed the results back in. Each tournament becomes a data point instead of a memory.
- **Better questions for my boater.** Knowing the historical patterns for the date and
  conditions makes the morning conversation with the boat owner sharper.

**As a compounding asset (ongoing)**

- **A weekly run** adds newly posted results; a daily scheduled refresh updates conditions
  and the phone pages before my next tournament.
- **Personal evidence grows.** As my own logs accumulate, recommendations can lean on my
  results as well as on public reports.
- **Back-testing keeps it honest.** Recommendations are judged by how they would have done
  on past events, not by how convincing they sound.

**As a demonstration of how I work**

This project is a small, complete example of skills that carry beyond fishing:

- **Problem framing.** Defining the real decision (what a co-angler controls) before
  building anything.
- **Data governance.** Building trust in data through provenance, validation and
  conflict handling.
- **Analytical rigor.** Separating signal from noise, and reporting honestly when there
  isn't enough signal.
- **Product thinking.** Building for the moment of use: a phone page that works with no signal
  on the water, not just a spreadsheet at home.
- **AI-assisted delivery.** I directed the design and build with Claude Code as an AI pair
  programmer: setting requirements, data rules and acceptance tests, and reviewing the
  output. It shows how one person can ship a working data product quickly and at zero cost.

## Constraints and trade-offs

| Decision | Trade-off |
|---|---|
| Zero budget: open data, Python's standard library, SQLite | No paid data feeds; some history is incomplete and is left as unknown |
| Public, authorized sources only | Slower data collection, but no legal or ethical exposure |
| Strict "never guess" rule | Fewer, smaller answers, but every answer is defensible |
| Personal tool first | Built for one user's workflow; not yet designed for others |

## Roadmap

- Grow my own logged results until they carry real weight in recommendations.
- Track recommendation accuracy against my actual tournament results.
- Re-run the "what holds up" analysis each season as the sample grows.

## Technical overview

| | |
|---|---|
| Language | Python 3.10+, standard library only |
| Storage | SQLite with source and import-batch tracking |
| Interface | Local web app; offline phone pages; an in-browser build using Pyodide |
| Statistics | Permutation tests, Benjamini-Hochberg false-discovery correction, back-testing |
| Quality | 75 automated tests |
| Size | About 10,000 lines of code across 29 modules |

Commands, screens and data rules are in the **[user guide](docs/user-guide.md)**.

```text
okee/        the application: importer, analysis, recommendations, web server, UI
tests/       automated tests
docs/        user guide
```

---

*A personal side project. Not affiliated with any tournament trail or organization.*
