# Passwords, keys and tokens

#### First: is the credential needed at all?

airuleset holds the infrastructure rights for all projects. Never ask the owner to mint or type a high-privilege key for one project. A project keeps only credentials that its product or CI uses regularly, limited to its own resources. Anything account-wide, organisation-level, admin or rare goes to airuleset as an issue with the label `infra-request`, plus a peer message when you are linked (a ticket alone wakes no session); airuleset applies the change and posts the result. A key for a paid AI service comes from airuleset too: one per project and place, with a monthly limit, never another project's key; the project logs what each call was for. For root, sudo or MCP access to a box, airuleset passes the need to remoteos, and remoteos confirms with the owner. Existing keys are removed only with the owner's OK per key, and `newlevel` access stays as it is.

#### Receiving CREDENTIALS FROM the User

A file they send you to read goes through `upload`; a value you will only hand to a program goes here.

1. `python3 ~/devel/airuleset/airuleset.py secret request <NAME>` prints one public one-time URL, or none and exit 1 when the lane is down. The link closes after 10 minutes; for an owner who is away add `--ttl 3600` (the maximum). The owner pastes the value there; you learn only that `<NAME>` is ready. Several names after each other share one page. The name has letters, digits and underscores only. A submitted URL is used up; to ask again run `secret forget <NAME>` first, or `--replace` while it is still pending. `--private` (tailscale/LAN) only when the owner asks for it; a plain-text LAN URL needs `--allow-plain` too.
2. `python3 ~/devel/airuleset/airuleset.py secret exec <NAME> -- <cmd>` runs the command with the value in the environment variable `<NAME>` (or `--env KEY`, or `--stdin`). Its stdout and stderr are filtered; a file it writes is not.

`secret list` and `secret status <NAME>` show only metadata.

**The vault is a delivery channel, not a store:** a value lives there for 8 hours (`--keep`, at most 24). What you will need again is stored when it arrives:

- `secret request <NAME> --persist ~/.secrets/<name>` writes a mode-600 file at the moment the owner submits it (`--persist-map NAME1=path1,NAME2=path2` for several).
- Requested without it: `secret exec <NAME> --persist ~/.secrets/<name> -- <cmd>` writes the file while the value is still there. It never overwrites an existing file.
- A key that two of our own programs share comes from no person: `secret generate --persist ~/.secrets/<name>` makes it and prints only its SHA-256.
- A one-time value (a bootstrap for a rotation) is not persisted. `--persist` refuses a path tracked by git.

**Using a stored file:** read `~/.secrets/<name>` first and the vault only when it is missing. `hooks/block-vault-store-read.sh` refuses to read it inside a Bash call (`cat`, `head`, `$(<…)`, `python3 -c open(…)`), because the value would land in the transcript. Instead:

- `airuleset.py secret exec --file ~/.secrets/<name> --env KEY -- <cmd>` (or `--stdin`);
- a script that reads the file, run by its path;
- the path as a key argument (`ssh -i`).

`airuleset.py secret inspect <path>` prints the format (bytes, lines, variable names, hash prefix, owner, mode), never the value. `redact-vault-output.sh` masks a value in tool output: one this machine knows always, and in the output of Bash and of every MCP tool, failed calls included, also what looks like a credential (a known format, or a value behind a name such as `…_TOKEN`). The source still holds the original, so the mark `<<REDACTED>>` must not be written into a file. To see a harmless text, run the reading command alone with `# airuleset:show-ok <reason>` at its end.

If a credential lands in the chat by accident, don't repeat it; mask it in the record of the session. Whether it is exchanged when that means work for people outside is the owner's decision, not a request you send them.

#### Delivering a CREDENTIAL TO the Owner

`python3 ~/devel/airuleset/airuleset.py secret show <NAME>` for a value in the vault, or `secret show --file ~/.secrets/<name>` for a stored one (refused when it is readable by others, a symlink or inside a git repo). It prints one public URL that shows the value once and then closes. The session never sees the value. The owner has to click it, so send it in a `❓` block with the `needs-owner-action` label and `--ttl 3600`. Don't print the value into the chat and don't ask the owner to `cat` a file.

#### From a stream to gatekeeper

A stream cannot open gatekeeper's `secret request` page (Cloudflare Access). It keeps the value in a mode-600 `~/.secrets/<file>` and asks with `airuleset.py gk-request --repo zbynekdrlik/airuleset --title "..."`, naming that file and the target name, never the value. The airuleset session then runs on the controller:

`python3 ~/devel/airuleset/airuleset.py secret relay --from <fleet name>:~/.secrets/<file> --to gatekeeper:~/.secrets/<target>`

A fleet name is one of `cli_fleet.REMOTE_HOSTS`, e.g. `david7@subdev`. The bytes go from ssh to ssh and are never printed or stored on the way. It never overwrites and never moves a private ssh key. It prints the `secret inspect` facts of both sides; they go on the ticket as the proof.
