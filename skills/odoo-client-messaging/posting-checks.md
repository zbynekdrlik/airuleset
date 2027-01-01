# Checks of a post to a client

`block-discuss-thread-name.sh` checks a stream's Discuss calls. Bypasses are logged and only for the case in the last column.

| Check | Goes into the call | Bypass | When |
|---|---|---|---|
| owner approval | `airuleset:owner-approved <ref>` | `airuleset:discuss-approval-ok` | internal post, no client |
| bound ticket | `Discuss-ticket: #<N>` | `airuleset:discuss-bind-ok` | channel bound to no ticket |
| signature | `ZbynekAI <N>` | `airuleset:discuss-sig-ok` | internal or old post |
| mention anchor with `partner_ids` | the anchor of `handover-compose.md` | `airuleset:discuss-mention-ok` | post without addressees |
| no future promise | `airuleset:artifact-verified <ref>` | none | |
| thread name | stream number, 30 characters | `airuleset:discuss-name-ok` | thread the owner already accepted |

`block-odoo-message-post-without-html.sh` guards `body_is_html`.

Two more checks have their own bypass: a close without a closing note (`block-fork-no-merge-issue-close.sh`), for a ticket without a client `airuleset:discuss-close-ok`; archiving a thread (`block-discuss-archive.sh`), `# airuleset:discuss-archive-ok <reason>`.
