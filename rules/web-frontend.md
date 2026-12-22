---
paths:
  - "*.html"
  - "*.css"
  - "*.js"
  - "*.ts"
  - "*.tsx"
  - "*.jsx"
  - "*.vue"
  - "*.svelte"
---

### Web frontend

- Define every CSS class you use in a component; a missing class makes the element invisible.
- Tests check that visible content renders (text, buttons, forms) and that it reacts. A frontend change updates its Playwright test.

### UI usage data drives UI layout

Controls added wherever there is room fill a screen with things used once a year.

1. **Every app with a UI logs the use of every control from the day it ships** (#1450), whatever the stack (HTML/JS, Leptos, React, Vue, Svelte): buttons, choices, toggles, saves, zooms, ranges and time pickers, not only opened views. A change that adds a control without it is not done.
   - Log the control, the view, the time and the action (click, change, open), with one delegated listener keyed on stable ids (such as `data-testid`), so that a new control needs no extra code.
   - Exclude test traffic by a marker that the test harness sets. Keep a year of data, so that yearly actions show up.
   - A read endpoint returns the usage per control: count, distinct days, last use, use during live windows.
2. **A UI review or redesign starts from that data.** Give each control a frequency class and confirm it with the owner: used every session = first glance; weekly = one click away; monthly or yearly = deeper; never = candidate for removal. Sorting the current layout anew is not a redesign.
3. **A new tab, panel or prominent control** names its frequency class in the PR and says why it needs that place. A rarely used function goes deep by default.
4. **An app with a UI and no usage log** gets a foundation ticket.
