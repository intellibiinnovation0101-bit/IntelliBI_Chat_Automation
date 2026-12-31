# IntelliBI Chat - go-live kit (Phase 1)

Nothing here switches chat on for anybody until you run **Switch On Chat.bat**. Installing only puts the service on the Office PC,
invisible. Every step is safe to run again, and every step that changes Windows undoes itself if its checks fail.

Fixed values (change only if you must): chat address `chat.intellibi.internal`, office IP `192.168.1.207` (own address, keep it out of the
router's DHCP range, like 202-205), service port `8650` on the Office PC only, HTTPS on port 443 of that address forwarded to it.

## Order

| # | Where | Do | What happens |
|---|---|---|---|
| 1 | Dell | `Make Chat Certificate (Dell).bat` | Signs a certificate for the chat name with the EXISTING IntelliBI Internal Root CA (never makes a second one). Writes `chat_app\certs\` and `private_packages\Chat_Certificate_Package.zip`. |
| 2 | Dell -> Office PC | carry the zip (private Drive / USB, **never GitHub**) and unzip the 3 files into `chat_app\certs` | `chat.key` is private. |
| 3 | Dell | `deploy\Chat_Deploy_Dell.bat` | Tests, your Y/N, then dev -> main -> prod on GitHub. Needs the empty repository `IntelliBI_Chat_Automation` under the same GitHub account (see "Repository"). |
| 4 | Office PC | `deploy\Chat_Deploy_OfficePC.bat` | Backs up private files, pulls prod, starts, checks, rolls back by itself if it does not answer. First time it also turns the folder into the repository. |
| 5 | Office PC | `chat_app\packaging\Install IntelliBI Chat.bat` | Python environment, `config.yaml`, connects to Identity, start-up task + watchdog, own IP, 443 forward, firewall, hosts line, certificate trust, and a real WebSocket handshake through the forward. |
| 6 | Office PC | `Chat WebSocket Proof.bat` (optional, 2 minutes) | Holds a WebSocket open for 2 minutes with an exchange every 25 s over the real path, prints PASS/FAIL, switches the echo socket off again. |
| 7 | Office PC | `Switch On Chat.bat` | Identity `chat_enabled: true` and `chat_apps: [hr]`; HRIntel `config\chat.json` enabled; restarts Identity and HRIntel (about 20 s of sign-in pause). Then prints a check list. |
| 7b | Office PC | `Switch On Chat (All Portals).bat` instead of 7 | The same, and also SalesIntel, OperationsIntel and PlacementIntel (found next to Identity by their `chat_glue.py`, whatever the folders are called). Restart those three portals afterwards. |
| 8 | each PC that should use chat | `Setup Chat PC.bat` | One hosts line. The Root CA is already trusted wherever `Setup IntelliBI Sign-in PC.bat` was run. |

Steps 3-4 can be skipped for a first trial: copy the folder to the Office PC by hand and start at 5.

`Check Chat.bat` shows OK / WARN / FAIL lines at any time and changes nothing. `Switch Off Chat.bat` removes the chat button again;
messages already sent are kept.

## What is touched

* Chat: its own folder, the scheduled task `IntelliBI Chat Server`, firewall rule `IntelliBI Chat (HTTPS 443, office network only)`,
  one second IP address, one 443 forward on that address, one hosts line, the Root CA trusted on the PC (already there).
* Identity: `credentials\clients.json` gets one extra entry (only the hash of chat's key; a dated copy is kept beside it) and,
  at switch-on, `config.yaml` gets `chat_enabled` / `chat_apps` (dated copy kept). Nothing else.
* HRIntel: `config\chat.json` only (dated copy kept).
* SalesIntel, OperationsIntel, PlacementIntel: not touched. IIS and eSSL: not touched.

## Undo

* Chat off for people: `Switch Off Chat.bat`.
* Remove the address: `powershell -ExecutionPolicy Bypass -File chat_app\packaging\setup_internal_url.ps1 -Remove`.
* Remove the hosts line on a PC: `setup_chat_pc.ps1 -Remove`.
* Remove the start-up task: `Unregister-ScheduledTask "IntelliBI Chat Server" -Confirm:$false`.

## Repository

`deploy\chat_deploy_dell.ps1` uses `https://github.com/intellibiinnovation0101-bit/IntelliBI_Chat_Automation.git` (same account as Identity).
Create that empty repository once on GitHub; the script does `git init`, adds the remote and refuses to commit keys, secrets, certificates,
databases, `config.yaml` or `private_packages`. If you prefer another name, edit the `$Url` line in `deploy\chat_deploy_dell.ps1` and pass `-RepoUrl` to `update_chat.ps1`.

## What could not be tested here

The Windows-only steps (scheduled task, netsh forward, firewall, hosts, adding the IP) were parsed with PowerShell and their logic reused from
Identity's proven scripts, but not run on Windows. The parts that can run anywhere were run: hosts-line add/remove on a copy, the WebSocket
handshake check against a live service (right origin accepted, wrong origin refused), the certificate tool with a throw-away CA, the
switch-on tool (dry run, apply, off, repeat), `/healthz`, and the whole chat suite.


## Phase 2 additions (all portals, hybrid pop-up, pictures)

Everything in Phase 2 is switched off until you switch it on, one portal at a time. Nothing here changes a portal that has no `config/chat.json`.

1. Copy the updated chat project to the chat PC and run **Update Chat** as before (restarts the chat service; the new tables are created on first start).
2. Update Identity (new Chat column on the director's access screen, per-person chat switch, `chat_apps` default now covers HRIntel, SalesIntel, OperationsIntel, PlacementIntel). Restart Identity.
3. Update the portals you want chat in (their own update tools). Each gets `chat_glue.py`, `chat_widget.py` and one script line in its page. Placement also adds the chat address to its page security policy, only while chat is on.
4. Switch on with the same tool, naming the portals: `python tools/switch_on_chat.py --identity <identity_app> --hr <HRIntel> --sales <counsellor_app> --ops <operations_app> --placement <PlacementIntel project> --apply`. Without `--apply` it only shows what it would change. Restart each portal named.
5. Add `http://crm.intellibi.internal` (and the Ops / Placement http addresses, if those portals are served over http) to `allowed_origins` in the chat service `config.yaml` if they are not already there; restart the chat service.
6. In Identity, open the access screen and use the Chat column to switch a person off if needed (everybody is on by default).

Undo: `python tools/switch_on_chat.py ... --off --apply` (or delete a portal's `config/chat.json`); each portal returns to exactly its earlier behaviour.

## Phase 3 additions (groups, announcements, edit and delete, pins, mentions)

Phase 3 changes the chat service and the chat window only. Portals keep the Phase 2 relay; they only need the new window script (`chat_widget.py` / `ibi_chat.js`) copied in by their usual update tools.

1. Copy the updated chat project to the chat PC and run **Update Chat**. The existing database is upgraded automatically on the first start (new columns and a pins table are added; no message is changed or removed).
2. Update the four portals so they carry the new window script, then restart each one. Until a portal is updated its people keep the Phase 2 window and still work (they simply do not see groups).
3. Optional settings in the chat `config.yaml` (defaults shown in `config.example.yaml`): `group_max`, `pin_max`, `edit_minutes`, `delete_hours`, `department_groups`, `announcer_departments`, `announcer_designations`.
4. On first start the service creates **Announcements** (read by everyone, posted only by HR and Directors) and one group per department that has two or more people. Membership follows the company directory on every sync.

What people get: **New group** (under the + button; anyone can create one, up to 50 people, the creator is the admin), group info (members, add, remove, make admin, rename, leave), @mentions (a mention rings even through Mute), edit for 15 minutes (shows "edited"), delete for everyone for 24 hours (leaves "This message was deleted"; the original text is kept hidden in protected storage for the retention period and is never shown in the window), and up to 5 pinned messages per conversation.

Not in Phase 3 (Phase 4): file attachments, the compliance export, the Internal Communication Policy acknowledgement in HRIntel, and the nightly purge of protected storage.

Undo: put the previous chat project back and restart the chat service. The extra columns are ignored by the earlier version; nothing else needs to be done.

## Phase 4 additions (files, compliance export, first-use notice, purge; HRIntel policy)

Nothing here is switched on by itself except the first-use notice and file sending, both inside the chat window. Update order: chat project, then HRIntel, then the four portals (new window script).

1. Copy the updated chat project to the chat PC and run **Update Chat**. The database upgrades itself (new `file` and `export_req` tables, one new message column). Restart the chat service.
2. **Virus scanning.** Files are checked by type and content, then scanned. The service looks for Windows Defender (`MpCmdRun.exe`) and then ClamAV. If neither is found, **every attached file is held back (not sent)** and `Check Chat Setup` shows a warning. To use another scanner set `scan_command` in `config.yaml` (use `{file}` for the file path) and the result codes. Test once with a harmless file after the update: send a PDF between two test accounts and download it.
3. **Where files live.** `data\files\` on the chat PC (random names). Back it up together with `data\chat.db`; it is never committed to git. Files and messages older than 3 years, and uploads never attached to a message, are removed by the nightly purge.
4. **Compliance export.** Directors (designation contains "Director") see **Settings > Compliance exports** in the chat window. A request needs a written reason (20+ characters). If the Director is in any of the private conversations asked for, another Director (or a person named in `export_second_approvers`) must approve first; the request cannot be approved by the person who made it. After approval the Director prepares the export once; the file is encrypted and the passphrase is shown once on screen and is not stored anywhere. Open it on any PC with `python tools\open_export.py <file>` (asks for the passphrase). Every step is in the audit trail (never with message text) and the yearly count is shown to every employee in their chat settings.
5. **First-use notice.** Each person sees a short notice the first time they open chat and must accept it (recorded with the time). They can read it again from their settings.
6. **HRIntel.** The Internal Communication Policy now sits next to the Attendance policy in Company Policies with its own acknowledgement (separate from onboarding). Have HR and the Director review the wording before go-live (HRIntel `screens-core.js`, `A.policyComm`, and `NOTICE` in `widget/chat.js`).

Undo: put the previous chat project back and restart. Files already stored stay on disk and are simply not shown.

## Phase 5 additions (out of office, purple dot)

Update order: chat project, Identity, HRIntel, then the four portals (new window script). Nothing breaks if one step is late: an older Identity or HRIntel simply means no automatic status, and people can still set their own.

1. **Chat.** Copy the updated chat project and run **Update Chat**. Two small tables are added to the database on first start. In the window, Settings > Out of office lets anyone set the last day away and an optional note (80 characters). It shows to everyone: purple dot, "Out of office until ..." in the header and in the people list.
2. **HRIntel (automatic).** Every 5 minutes HRIntel lists people who have approved leave today and no punch-in 30 minutes after their own shift start (half-day leave counts the same). Nothing is said before the punches are known up to that time, on a weekly off, on a published holiday, or for someone not linked to the punch device. A punch-in clears it. Only approved leave counts; the Director can include pending requests with the HR setting `chat_away_pending` = `1`.
3. **Identity.** New `/api/chat/away` gives chat only the employee ID and the last day of the leave. Never the type of leave or the reason. Restart Identity after updating.
4. **Chat settings** (defaults in `config.example.yaml`): `away_enabled`, `away_poll_seconds`, `away_stale_minutes`. A list older than 40 minutes is ignored, so a stopped HRIntel never leaves people stuck as away. A status someone set by hand wins over the automatic one.

Undo: put the previous chat, Identity and HRIntel files back and restart. The new tables are ignored by the earlier versions.
