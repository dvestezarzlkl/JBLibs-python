# JBLibs development rules

Start with [the module map](MODULES.md) before adding or moving a capability.
Check the owning API and an existing caller, fully annotate changed interfaces,
and update the map when API ownership or a documented contract changes.
For menu work read the complete [menu contract](c_menu.md) first: lifecycle
hooks, item/result types, data mapping, common application base and headers.
Keep its executable examples and lifecycle tests current when changing behavior.

## Shared terminal interaction contract

- Use the [shared table renderer](table.md) for multi-column lists. Menu consumers use `table.render_table_rows()` and keep action keys and data on `c_menu_item`. Plain reports use `table.render_table()`. Define widths, formatting and alignment with `TableField`.
- Follow the [paged table example](table.md#stránkovaná-tabulka). Place a choice-less column heading in the menu body directly above the rows, followed by the action section and actions. Reserve application headers for context. In paged selectors mark the heading, section and fixed actions with `still=True` in source order. Test filtering, empty matches, refresh, original selection identity and both page boundaries.

- Use `c_menu_item(text)` without a choice/callback for static text. Disabled actions render an empty shortcut; do not imply an application is OFF merely because an action cannot be selected. Keep `atRight` concise (state/count/value), split longer diagnostics into separate bounded informational menu rows; preserve dynamic width rather than inflating the entire menu with an exception message.

- Long generic choice lists opt into `input.select(..., itemsOnPage=N)`; use its existing `c_menu` pagination/filter flow rather than a new input API. `0` preserves old behavior; stable choice/data across pages, cancel never returns a navigation item, and menu key bindings are instance-local.

- `c_menu`, `input.py` and `term.py` are shared framework code. Fix generic terminal/menu/input behavior here, not separately in each consumer.
- Use `input.select_check()` for checkbox dialogs. It delegates input and rendering to `select()`; consumers own only options and the application meaning of a saved selection.
- A valid accepted menu/choice action that can hand control to application work must provide immediate visible feedback before the application callback starts. This prevents repeated key presses while a slow action is already running.
- Use the shared processing-feedback contract instead of hand-written `print("working...")` messages:
  - callable `c_menu_item` actions inherit `c_menu.processingText`;
  - `select()` and `confirm()` provide the same immediate feedback;
  - `processingText=""` explicitly disables it;
  - canonical placeholder is `{value}`; `%v%` is a supported compact alias.
- The feedback is emitted only after a valid accepted choice. ESC, invalid keys and incomplete multi-key choices must not emit it.
- Submenu navigation does not need processing feedback because the immediate screen transition is already visible feedback.
- Do not enable selected-value feedback for secret-bearing input such as passwords, tokens or credentials. General free-form `get_input()` remains opt-in/non-progress by default.
- Processing feedback must be flushed before the application callback starts.
- Terminal key input must frame exactly one CSI/SS3 sequence at its final byte; never read until idle after a complete key. Only a genuinely standalone ESC within the bounded ambiguity window may invoke Back. Ignore unsupported/incomplete escape tokens after registered-key dispatch without clearing selection or treating them as choices. Keep rapid-repeat and fragmented PTY regression tests.
- Keep the API backward compatible: add new optional parameters only at the end of existing signatures unless a breaking change is explicitly intended. Preserve imported public compatibility names such as term.sleep_ms, even if the defining module no longer calls them; check real consumers before removing re-exports.

## Reference documentation

Use the [decision map](docs/README.md) to choose the owning API and confirm
platform support. Update the owning reference in the same logical change as
any public signature, return/cancellation contract, side effect, or platform
support change. Check its examples against the implementation and update
the map links when the documented route or owner changes.

## Versioning and verification

- Read-only SSH/admin command output is parsed in a fixed C locale. Effective sudo is tri-state: a successful policy query is conservatively privileged, only an explicit denial of the selected account proves no sudo, and all other failures remain unknown. Never infer absence of sudo solely from group membership or sudo exit status. Explicit denial must be evaluated before exit status 0: sudo 1.9.15p5 list mode has been observed returning 0 with a denial. Test real ordinary/direct-sudo users plus localized environment and policy-query failures.

- Generic local Samba passdb lifecycle belongs in `samba_passdb.py`: supported standalone local backends only, no implicit Unix sync, verified local identity and passdb read-back, secrets through stdin only, protect UID0 and the app-owned SFTP service account. Ordinary user workflows must never reset service credentials or edit shares/ACL. A Unix/Samba two-backend change is not atomic; report partial failure explicitly.

- Fresh-SSH ACK copy/paste commands use `session_ack.build_ssh_ack_commands()` with the same `get_ssh_ports()` and `getInterfaces()` discovery; keep the standalone remote command fallback. This is display-only, disables multiplexing and never weakens token, fresh-transport or rollback checks. Preserve legacy interface fields and expose all address candidates separately.

- When a source file has its own `__VERSION__`/version marker, update it for behavior changes according to compatibility impact.
- Whole-account emergency revocation must use `expire_system_user()` (`usermod --expiredate 1`) before cleanup; `passwd -l`/password lock is not an account-disable primitive because public-key authentication can remain usable. The helper is idempotent for a missing account and must refuse UID0.
- Short-lived account cleanup that needs TTL to end existing interactive access should compose `terminate_system_user_sessions()` after whole-account expiry and before user deletion. The helper must terminate logind session scope first when available, then verify the account UID owns no remaining processes; UID0 always fails closed. Keep this generic lifecycle primitive in JBLibs rather than duplicating `loginctl`/`pkill` in consumers.
- Managed filesystem mutation shared by Desired-State consumers belongs in `managed_fs.py`: use fd-based no-follow parent traversal, bounded exact snapshots, atomic regular-file replacement and non-recursive rollback. Never add a generic recursive delete/tree-sync or shell execution primitive to this layer.
- Shared systemd failed-state recovery belongs in `systemdService.c_unit.resetFailed()`. Keep it narrow: reset only the failed marker, verify raw ActiveState read-back, and do not silently start/stop/enable/disable or edit unit files.
- Keep the package `__version__` and README version current for released JBLibs behavior.
- Shared UI changes require focused tests for both the library behavior and at least one consuming sys_apps path after the submodule pointer is updated.
- The reusable desired-state parser/model/planner lives in `desired_state/`. Keep it consumer-neutral: it may parse/validate documents, match targets, resolve named non-secret resources, register capability handlers and build deterministic plans, but it must not know about SysApps Hub/DB, menus, Redmine or remote shell transport. Unknown fields/capabilities fail closed. Actual host mutation, guarded apply, verification, rollback and audit are consumer orchestration responsibilities unless/until a reusable transactional primitive is explicitly designed here.
- The historical `cfg_agent_executor` syntax is compatibility input only. Parse it in a separate legacy layer and translate opcodes explicitly; do not make ambiguous historical tokens the canonical typed API.
- Read-only SSH authentication history is shared system capability in `ssh_login_history.py`. Keep collection bounded, use argument-vector subprocess calls only, prefer journald but retain `/var/log/auth.log` fallback for older systems, and return normalized events rather than raw authentication-log lines. Never expose key fingerprints, PAM payloads, tokens or arbitrary raw log content through the public history API.
- Public `authorized_keys` mutation shared by guarded identity/template workflows lives in `ssh_authorized_keys.py`. It must remain public-key-only, additive by default, atomic, bounded and rollbackable from an exact snapshot. Reject symlinked `.ssh`/`authorized_keys`, never broaden permissions, never remove unrelated/external keys during ensure, and never add private-key handling. Keep line validation shared through the read-only parser in `ssh_security`.
- Generic Unix group membership used outside SFTP belongs in `systemUserManager.get_user_groups()` / `ensure_user_group()` / `remove_user_group()`. Keep it idempotent, validate both user and group, never change the primary group implicitly, and use argv-only system commands. SFTP-specific group policy may wrap these primitives but consumers outside SFTP must not import `sftp.userGrps` merely for generic account management.
- Explicit primary group changes use `set_user_primary_group` with verified local files NSS account/group identity, UID/GID expectations and membership read-back. UI must enforce non-admin/managed ownership policy and explain usermod home ownership effects. No implicit primary-GID changes or claimed filesystem rollback.

- Shared SSHD configuration ownership lives in `sshd_config.py`. Do not implement a second drop-in/main-config backend in SFTP, SSH Manager or another app. Backend selection is capability/configuration driven: if the validated global `sshd_config` actively Includes the managed `sshd_config.d` directory, use a dedicated drop-in; otherwise use a clearly marked `# BEGIN/END SysApps managed SSHD: <id>` block in the main config before the first `Match`.
- The main-config backend is a legacy compatibility fallback, not the preferred layout. When an active drop-in Include later becomes available, Apply must remove the corresponding managed main-config block and move policy state to the drop-in. Never keep duplicate active policy in both backends.
- SSHD compatibility must be detected from effective parser/config capabilities, not Ubuntu/OpenSSH version strings. Keyboard-interactive policy must use the shared capability detection for `KbdInteractiveAuthentication` versus `ChallengeResponseAuthentication`. Test the actual destination scope with `match_scope=True` when rendering Match rules. OpenSSH 7.6 accepts KbdInteractiveAuthentication in Match but ChallengeResponseAuthentication only globally. If both effective output keys exist, the connection-specific kbdinteractiveauthentication value takes precedence over the global challengeresponseauthentication input. Never rewrite a global setting to satisfy a per-user policy.
- Legacy SSHD managed blocks must remain independent (never nested). Recognize all three exact supported marker families: generic SysApps managed SSHD, historical SysApps SFTP user, and oldest SYS_APPS SFTP. The shared legacy_sftp_markers helper supplies the SFTP aliases for migration/removal. Existing enclosed leaf is pending until explicit Apply separates it; reject removal of an outer block with any nested policy and reject malformed/crossed/duplicate marker pairs. Never change live configuration during Update or status. Test actual OpenSSH parsers with isolated Ubuntu 18.04/24.04 CI fixtures when changing capability detection or managed Match placement.
