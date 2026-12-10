# JBLibs development rules

## Shared terminal interaction contract

- `c_menu`, `input.py` and `term.py` are shared framework code. Fix generic terminal/menu/input behavior here, not separately in each consumer.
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

## Versioning and verification

- When a source file has its own `__VERSION__`/version marker, update it for behavior changes according to compatibility impact.
- Keep the package `__version__` and README version current for released JBLibs behavior.
- Shared UI changes require focused tests for both the library behavior and at least one consuming sys_apps path after the submodule pointer is updated.
- The reusable desired-state parser/model/planner lives in `desired_state/`. Keep it consumer-neutral: it may parse/validate documents, match targets, resolve named non-secret resources, register capability handlers and build deterministic plans, but it must not know about SysApps Hub/DB, menus, Redmine or remote shell transport. Unknown fields/capabilities fail closed. Actual host mutation, guarded apply, verification, rollback and audit are consumer orchestration responsibilities unless/until a reusable transactional primitive is explicitly designed here.
- The historical `cfg_agent_executor` syntax is compatibility input only. Parse it in a separate legacy layer and translate opcodes explicitly; do not make ambiguous historical tokens the canonical typed API.
- Read-only SSH authentication history is shared system capability in `ssh_login_history.py`. Keep collection bounded, use argument-vector subprocess calls only, prefer journald but retain `/var/log/auth.log` fallback for older systems, and return normalized events rather than raw authentication-log lines. Never expose key fingerprints, PAM payloads, tokens or arbitrary raw log content through the public history API.
- Public `authorized_keys` mutation shared by guarded identity/template workflows lives in `ssh_authorized_keys.py`. It must remain public-key-only, additive by default, atomic, bounded and rollbackable from an exact snapshot. Reject symlinked `.ssh`/`authorized_keys`, never broaden permissions, never remove unrelated/external keys during ensure, and never add private-key handling. Keep line validation shared through the read-only parser in `ssh_security`.

- Shared SSHD configuration ownership lives in `sshd_config.py`. Do not implement a second drop-in/main-config backend in SFTP, SSH Manager or another app. Backend selection is capability/configuration driven: if the validated global `sshd_config` actively Includes the managed `sshd_config.d` directory, use a dedicated drop-in; otherwise use a clearly marked `# BEGIN/END SysApps managed SSHD: <id>` block in the main config before the first `Match`.
- The main-config backend is a legacy compatibility fallback, not the preferred layout. When an active drop-in Include later becomes available, Apply must remove the corresponding managed main-config block and move policy state to the drop-in. Never keep duplicate active policy in both backends.
- SSHD compatibility must be detected from effective parser/config capabilities, not Ubuntu/OpenSSH version strings. Keyboard-interactive policy must use the shared capability detection for `KbdInteractiveAuthentication` versus `ChallengeResponseAuthentication`. Test the actual destination scope with `match_scope=True` when rendering Match rules. OpenSSH 7.6 accepts KbdInteractiveAuthentication in Match but ChallengeResponseAuthentication only globally. If both effective output keys exist, the connection-specific kbdinteractiveauthentication value takes precedence over the global challengeresponseauthentication input. Never rewrite a global setting to satisfy a per-user policy.
- Legacy SSHD managed blocks must remain independent (never nested). Recognize all three exact supported marker families: generic SysApps managed SSHD, historical SysApps SFTP user, and oldest SYS_APPS SFTP. The shared legacy_sftp_markers helper supplies the SFTP aliases for migration/removal. Existing enclosed leaf is pending until explicit Apply separates it; reject removal of an outer block with any nested policy and reject malformed/crossed/duplicate marker pairs. Never change live configuration during Update or status. Test actual OpenSSH parsers with isolated Ubuntu 18.04/24.04 CI fixtures when changing capability detection or managed Match placement.
