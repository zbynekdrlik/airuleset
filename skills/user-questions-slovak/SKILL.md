---
name: user-questions-slovak
description: Template and examples for every question to the owner — Slovak, self-contained, no jargon. Auto-loads on AskUserQuestion.
user-invocable: false
---

### Questions to the owner: template and examples

The owner reads the question on a phone or in the terminal, hours later, with no memory of the ticket. He should understand it in one read and answer with a number or one sentence. `stop-check-question-quality.sh` checks the shape when he is away.

#### Template

```
**Otázka — projekt <meno> (<čo projekt robí>):** <Prvá veta: čo je tá vec, o ktorej sa rozhoduje. Potom čo sa stalo a prečo sa pýtaš. 2–4 krátke vety, bez žargónu.>

• <možnosť A> (odporúčam) — <čo to znamená pre teba>
• <možnosť B> — <čo to znamená pre teba>

❓ NEEDS YOU: <jedno rozhodnutie, celou vetou>
```

- Blank lines between the parts keep it readable. The ping carries everything from the `**Otázka` line to the `❓` line, so the whole question has to be inside the block; text above it does not reach the owner.
- Everything before the first option counts as the introduction: at most 600 characters. Keep the whole block under about 1500, because a longer one is cut in the middle. Measurements, code and architecture belong on the ticket.
- A question about a design of a project on the house stack has one more line under the introduction, `Spoločné časti: <čo sa berie z ktorého stacku; čo nové pôjde do ktorého; čo ostáva doma a prečo>`, in words the owner knows with the stacks by name (`stránka a ikona z wstack`), not names of crates. They asked to see it every time.
- Options are always bullets. An open question offers candidates and `• iné — napíš vlastnú odpoveď`.
- The decision line makes sense on its own and has at least 25 characters: "schváliš nasadenie verzie X na PROD?", not "voľba 1/2/3?".
- The delivery numbers the options. A reply `1` means your first bullet.
- A question kept on a ticket says so once in the introduction, `(sledované na #258, kontrola obrazu)`. Without it the footer counts the question and the ticket as two; `airuleset.py stream-wait --track 258 '<words of the question>'` corrects that afterwards.

#### One question, one decision

The reply comes back as one message, so a block with several decisions cannot be answered. Ask the first one, keep the others on their tickets (`needs-answer`) and ask the next after the answer. The same holds for "U N?": go through the waiting questions step by step, each as a full block; the `--waiting` table is only for you.

When a decision covers many tickets, cut it into small questions rather than one sweeping one.

#### Everything named is explained

- A ticket or PR gets a few plain Slovak words on what it is about, translated from its title: `#258 (kontrola obrazu a zvuku pred spustením)`. A range such as `#684–#740` says nothing: name the few that matter or describe the group ("asi 50 starších úloh okolo prehrávača").
- If the question touches a second project, say what that project does and how the two are connected.
- Technical terms are replaced by what they mean for the owner.

#### Asking again

- Woken again with no message from the owner since: only the bare `❓ NEEDS YOU:` line, byte-identical. An `❓ ASKED` question is not repeated; the footer `U` and the `needs-answer` label carry it.
- After any other conversation: the whole block again, as if for the first time. A pointer such as "pýtal som sa skôr" or "tá otázka stále platí" does not replace it; the hook blocks these.
- `python3 ~/devel/airuleset/airuleset.py question-block` prints your last delivered block.

#### Channel

For an owner who is away use the `❓` text line. It waits without a limit. An `AskUserQuestion` dialog continues by itself after about 60 seconds; an unanswered dialog is not an answer, so ask the same question again as a `❓` block. The dialog is fine while he is at the terminal.

#### Approval of a text for a client

- The whole proposed message stands in the block as a `> ` quote. A link, a file path or "pozri draft na tikete" does not replace it; a link may be added for an attachment. A text over about 1500 characters is split into two approvals.
- Name the target on its own line: `Vlákno: „<presný názov>"`, with the deep URL.
- One draft per question. Further finished drafts wait on their tickets until this one is answered. Several tickets that one message closes are listed as statements, not as more drafts.
- How to write the message itself: `skills/odoo-client-messaging/handover-compose.md`.

#### Questions about a client's Odoo task

This applies where the client has a task board (miva; slovnormal has none). The block adds:

- the Odoo task: its name, its current stage and a working link `https://<instancia>/odoo/project/<pid>/tasks/<tid>` (or `/odoo/action-<xmlid>/<id>`). A raw model-form link (`/odoo/project.task/<id>`) opens a form without the custom tabs and buttons. A GitHub `#N` only stands next to it;
- the origin: which thread or meeting it came from and what the client asked for;
- `Prílohy: att <ids> prečítané (<čo v nich je>)` or `Prílohy: žiadne`, after you have read the attachments of the task. This line does not count towards the 600 characters.

Without a board task leave these lines out.

#### Examples

Not understandable, because it assumes the owner knows #137, the connection to the other project and the jargon:

> Ticket #137: nasadenie novej obs.dll reštartne OBS, čo predtým rozbíjalo stream. Príčinu už vyriešil restreamer (#255, zmergované). Chýba živé potvrdenie na rigu. Čo s #137?

The same question, understandable:

> **Otázka — projekt camera-box (ovláda kamery a OBS pre kostolný živý prenos):** Ide o aktualizáciu jednej súčasti OBS, pri ktorej sa OBS musí reštartovať. Kedysi to na pár sekúnd rozhodilo zvuk a obraz. Tú chybu medzitým opravil náš druhý projekt restreamer, ktorý berie hotový prenos z OBS a posiela ho na web, takže dnes by mal reštart prejsť hladko.
>
> • **Zavrieť ako vyriešené (odporúčam)** — oprava je nasadená a beží.
> • **Najprv overiť naživo** — úloha počká na najbližší prenos, istejšie, ale neskôr.
>
> ❓ NEEDS YOU: zavriem úlohu o aktualizácii OBS hneď, alebo až po overení pri živom prenose?

A question about a client's task:

> **Otázka — projekt odoo-erp (Odoo pre výrobnú firmu: objednávky, sklad, faktúry):** Klient vo vlákne „IT-Vyroba 1" nahlásil, že sa pri výrobe neprenáša číslo šarže na hotový výrobok. Oprava je pripravená, ale dá sa spraviť užšie alebo širšie.
>
> Úloha: „Číslo šarže v IT-Výroba" (V riešení) — https://erp.klient.example/odoo/project/4/tasks/503
> Prílohy: att 812 prečítané (snímka výrobného príkazu bez šarže)
>
> • **Len výrobky so sledovaním šarží (odporúčam)** — ostatné objednávky sa nezmenia.
> • **Všetky výrobky** — jednotné správanie, ale zmení sa aj to, čo dnes funguje.
>
> ❓ NEEDS YOU: opravím prenos šarže len pre výrobky so sledovaním šarží, alebo pre všetky?
