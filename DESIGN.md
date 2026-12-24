# Design direction

**Job of the page:** help one person decide what to apply to next. Everything else is secondary.

**Shape:** shortlist and reader. A ranked list on the left, the whole job on the right, and Apply, Save, Applied and Hide
always in the same place. Marking a job moves on to the next one, so the list works like an inbox. On a phone a job opens as its own screen.

**Colour:** from a circuit board, because the first-choice jobs are FPGA jobs.

| Role | Light | Dark | Used for |
|---|---|---|---|
| Board green | `#14563f` | `#7fcba8` (header `#0e3b2b`) | header, selected job, links, score bars |
| Copper | `#a8480f` | `#e58b4e` | only the Apply button and the word "New" |
| Neutrals with a green cast | `#e9eeea`, `#fbfcfb`, `#15211c` | `#0d1310`, `#141c18`, `#e4ece7` | list, reader, text |

Chart pair (checked for colour blindness and contrast): Entry and Mid `#0f8a5f` / `#3fa27c`, Senior `#c2571a` / `#d9773a`.

**Type:** Archivo, self-hosted (SIL Open Font License). Its width axis gives wide titles and normal-width text from one file, and its figures line up in columns.

**Rules**
- Flat surfaces. Only things that float (dialog, message, chart tooltip) have a shadow.
- One corner radius, 4px. No pills or cards inside cards.
- Two facts get a box in the list, pay and work mode, because they are asked for most when skimming. Square 4px corners, no colour coding. Only pay has a tint. Every other fact stays plain text.
- The time window comes first in Market trends and is always visible. It works together with every filter.
- A figure from little data says so next to it: how many days were collected, and the number of jobs behind each amount.
- Say what is known in words ("Sponsors visa", "Years not stated") and quote the posting as evidence.
- Chart titles are the question the chart answers.
- Every empty state says why it is empty and what to do next.
- Follows the system theme, with a switch. It is read in daylight and at night.
- No motion except the short message after marking a job.
- Sign-in is one password field on the same flat surface. The page says when a mark has not reached the account yet, and stays quiet otherwise.
