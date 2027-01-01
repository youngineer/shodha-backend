# Design direction

**Job of the page:** help one person decide what to apply to next. Everything else is secondary.

**Dials:** ENERGY 1, RHYTHM 2, MOTION 2. A calm tool that is opened several times a day.

**Shape:** shortlist and reader. A table on the left with the figures that decide between two jobs (fit, salary, and when it was posted
and found), the whole job on the right, and Apply, Save, Applied and Hide always in the same place. Every column heading sorts.
Resting on a row, or reaching it with the keyboard, opens a small block with what is left of the pay, the living costs and the work visa. Touch screens have no hover, so there the open job shows them.
The job opens with six answers in fixed places: fit, pay, experience, work mode, visa, posting date. Below them come the words of the posting they rest on.
Marking a job moves on to the next one, so the list works like an inbox. Below 1200px a job opens in place of the table, and on a phone each row is a short block.

**Frame:** the header and the footer never move, only the middle scrolls. They take part in the page grid instead of floating over it, so nothing can hide behind them.
The header greets the owner by name in its middle, and holds the account: sign-out is an icon next to the theme switch. Under 720px it takes two rows, greeting and account above, views and currency below.
The footer is a single line: one short motivational line, and the few controls about data. The line has no quotation marks, no author and no first person, and a new one comes every 5 seconds. A notice about marks that are not synced, or that are only in this browser, takes its place together with the button that deals with it.

**Colour:** from a circuit board, because the first-choice jobs are FPGA jobs.

| Role | Light | Dark | Used for |
|---|---|---|---|
| Board green | `#14563f` | `#7fcba8` (header `#0e3b2b`) | header, selected job, links, score bars |
| Copper | `#a8480f` | `#e58b4e` | only the Apply button and the word "New" |
| Neutrals with a green cast | `#e9eeea`, `#fbfcfb`, `#15211c` | `#0d1310`, `#141c18`, `#e4ece7` | list, reader, text |

Chart pair (checked for colour blindness and contrast), used only for level. Other marks are board green or neutral: Entry and Mid `#0f8a5f` / `#3fa27c`, Senior `#c2571a` / `#d9773a`.

Pay against living costs has four tiers, asked for by the owner. They are a scale and not decoration, so they appear only on that rating, and always with the word and the points.

| Tier | Light | Dark | Look |
|---|---|---|---|
| Low, Medium, High | red `#a3261a`, orange `#874600`, green `#1b6541` | `#ff9d8f`, `#ffb868`, `#8fd3ad` | coloured text on a pale tint of the same hue |
| Best | `#08803f` | `#2fe08a` | the only solid one, so it stands apart from High even without seeing colour |

**Icons:** a sun and a moon for the theme switch and a door with an arrow for signing out, because they are the known signs for it, each with a tooltip and a spoken name. The tab icon is a green briefcase. Nothing else has an icon.

**Motif:** the corner mark that shows where pin 1 of a chip is. It marks the open job in both lists, and the sign-in form. Nowhere else.

**Type:** Archivo, self-hosted (SIL Open Font License). Its width axis gives wide titles and normal-width text from one file, and its figures line up in columns.

**Rules**
- Flat surfaces. Only things that float (dialog, message, tooltip, hover block) have a shadow.
- One corner radius, 4px. No pills or cards inside cards.
- In the list only work mode and the tier have a box. Every other fact stays plain text. In the reader only a warning has one, because it can make the job not worth reading.
- A filter in use is always visible. When its control is folded away, a button with its value takes its place and removes it.
- The keys S, A and H are shown on their buttons only while they work, which is when the list or the job has the focus.
- A message never covers the bar with Apply.
- Money follows one switch in the header (USD, INR, SGD). The reader still quotes the pay as the posting states it.
- An estimate always says so. What the posting says and what we work out never look the same.
- Unknown values are written in words, stay quiet, and sort last in both directions.
- Market trends answers four questions in order: which skills rise, Entry and Mid against Senior, pay against living costs, what shifted. Each has its own chart form. Everything else is a closed row that already shows its answer.
- The time window comes first in Market trends and stays visible while scrolling. It works with every filter. Pay against living costs is the exception: it uses every open job, because one window has too few with stated pay, and says so.
- A difference is shown only when it is 5 points or more and larger than chance explains. Until two full periods were watched, the page says newer and older postings, never grew.
- A figure from little data says so next to it: how many days were collected, and the number of jobs behind each amount.
- Say what is known in words ("Sponsors visa", "Years not stated") and quote the posting as evidence.
- Chart titles are the question the chart answers.
- Applications has the same list and reader as Jobs, but nothing to decide, so it has no shortcuts and no scores. Opening the PDF is its main action and is board green, because copper belongs to Apply.
- A missing description or PDF is said in words. There is never a button that leads nowhere.
- "Copy sara cmd" under the job title is a quiet text button, because it is used once per interview. It copies a terminal command with the job id and sends nothing.
- Every empty state says why it is empty and what to do next.
- Follows the system theme, with a switch. It is read in daylight and at night.
- Loading shows still rows of the height the list will have, and says what is loading.
- No motion except the short message after marking a job and two typewriters asked for by the owner: the word in the greeting and the footer line. They move nothing around them, stop while the page is out of sight, and do not type when the system asks for reduced motion.
- Sign-in is one password field on the same flat surface. The page says when a mark has not reached the account yet, and stays quiet otherwise.
