__version__ = "1.3.11"

# 1.3.11: audited logrotate plans and no-follow metadata for large log files.

# 1.3.10: list systemd units and files independently of localized or indented headings.

# 1.3.9: shared 7z listing, integrity checks and encrypted single-payload archives.

# 1.3.8: F3 scope for menu labels, right-hand values and selected table fields.

# 1.3.7: shared full-text menu search over complete formatted table rows.

# 1.3.6: validate SSH import names via get_input and protect existing manager files.

# 1.3.5 keeps complete descriptions in systemd unit listings.

# 1.3.4: guarded idle unwind with exit veto and shared config serialization snapshots

# 1.3.3: optional safe menu idle exit with stack protection and bounded key waits

# 1.3.2: stable table headers/actions, page ranges and single-page selection in select()

# 1.3.1: optional explicit F5 data refresh hook and select item provider

# 1.3.0: native Windows terminal backend with unchanged Ubuntu menu contract

# 1.2.75: optional PowerShell identity file in shared fresh-SSH commands

# 1.2.74: shared table column alignment and swap process rendering

# 1.2.73: expose individual rendered table rows for interactive menus

# 1.2.72: declarative terminal tables with cell formatting, decoration and visible widths

# 1.2.70: shared select_check() and dotted systemd unit names

# 1.2.66: shared fresh-SSH acknowledgement one-liners with all IPv4/IPv6 addresses

# 1.2.65: render information and unavailable actions without false OFF markers

# 1.2.64: optional select() pagination/filter; instance-local c_menu keys

# 1.2.63: add verified systemd reset-failed recovery primitive
# 1.2.62: add safe transactional managed-file/directory primitives
# 1.2.61: add generic verified session/process termination for short-lived system accounts
# 1.2.60: add whole-account expiry primitive for fail-safe temporary access revocation

# 1.2.59: add strict non-interactive locked system-user create/remove lifecycle primitives
# 1.2.58: add generic safe system-user group inspect/ensure/remove primitives
# 1.2.57: add transactional public authorized_keys snapshot/additive ensure/restore helpers
# 1.2.56: add bounded read-only SSH login history from journalctl with auth.log fallback
# 1.2.55: add reusable desired-state parser/model/target/resource/planner core and legacy cfg_agent_executor structural parser
# 1.2.54: preserve term.sleep_ms compatibility re-export for existing consumers

# 1.2.53: frame one CSI/SS3 terminal key at a time; ignore unsupported escape tokens in c_menu

# 1.2.52: global managed CIFS availability invariant/reconcile for Apply+boot and post-restart SSH service verification
# 1.2.51: fresh-SSH acknowledgement recovers SSH transport metadata across sudo from verified sshd process ancestry
# 1.2.50: expose one read-only SSHD port resolver from effective sshd -T output
# 1.2.49: locked Unix password audit distinguishes a preserved shadow hash from a lock with no password
# 1.2.48: SSH effective audit exposes UsePAM so PAM-backed TOTP enforcement can be classified safely
# 1.2.47: SSH TOTP audit follows PAM include/substack chains and detects globally required Google Authenticator
# 1.2.46: recognize oldest SYS_APPS SFTP markers, repair enclosed leaf on explicit Apply, fail closed on malformed/nested deletion
# 1.2.45: scope-aware keyboard-interactive capability probe, effective legacy flag precedence and independent legacy marker blocks
# 1.2.44: shared capability-driven sshd managed-config backend (active drop-ins or marked main-config fallback), effective probes and legacy migration
# 1.2.43: Samba config validation plus one-shot full smbd restart recovery when managed CIFS remount still fails after reload/close-share
# 1.2.42: capability-based SFTP sshd backend supports systems without active sshd_config.d Include, with effective validation and rollback
# 1.2.41: reusable interactive IPv4/IPv6 CIDR list editor with canonical normalization
# 1.2.40: password changes preserve an existing Unix password lock; unlock remains explicit
# 1.2.39: reusable Unix password lock/unlock helpers for system users
# 1.2.38: read-only SSH administrator security audit (UID0/sudo, keys, password, TOTP/PAM, effective sshd)

# 1.2.37: reusable fresh-SSH acknowledgement guard with optional expected-user verification
# 1.2.36: SambaVault CIFS waits for smbd.service at boot; unchanged Apply migrates legacy managed fstab entries without disconnecting mounted targets

# 1.2.35: fs_utils supports legacy lsblk without MOUNTPOINTS/PTUUID and backfills PTUUID through blkid
# 1.2.34: shared terminal() command console with dynamic header/footer, static title, context callbacks, declarative prefix dispatch/help and isolated history
# 1.2.33: c_menu/select/confirm immediately acknowledge accepted choices before processing
# 1.2.32: SSH user discovery ignores /home folders without matching system accounts
# 1.2.31: SFTP fixes group removal, managed Samba credentials/init retry and validates sshd config before restart
# 1.2.30 hotfix: Samba/CIFS Apply detaches only changed targets and preserves unchanged busy mounts
# 1.2.30: SFTP resolves managed mountpoint templates and disabled per-user mountpoints before Apply
# 1.2.29: c_menu flushes each rendered ANSI frame before blocking for keyboard input
# 1.2.28: Samba/CIFS batch failures expose their concrete exception; non-empty managed targets use a typed error with target path
# 1.2.27: pre-delete SFTP backup drops empty detached mount targets and preserves only targets containing underlying data
# 1.2.26: reusable timestamped directory backups and optional SFTP pre-delete home archival
# 1.2.25: recursive SFTP jail cleanup detects bind mounts via mountinfo and fails closed
# 1.2.24: managed Samba shares refresh live access connections and SFTP cleanup refuses hidden mounted data
# 1.2.23: Samba/CIFS batch defers physical cleanup, preserves recreated targets, and uses correct SFTP share identity
# 1.2.22: SFTP reconciliation accepts in-memory config and exposes concrete per-user apply errors
# 1.2.21: c_menu consistently honors onExitMenu=False for ESC, endMenu, and registered-key exit paths
# 1.2.20: SFTP Apply reconciles Samba RO/RW changes even when alias and real path stay unchanged
# 1.2.19: c_menu adds a persistent global title context with per-menu opt-out
# 1.2.18: system disk detection follows child partitions and filtering removes the complete live system disk
# 1.2.17: missing lsof no longer terminates applications during SFTP mount module import
# 1.2.16: c_menu exits cleanly on Ctrl+C while waiting for input without swallowing interrupts from active actions
# 1.2.15: SMTP messages include the required RFC Date header before transport
# 1.2.14: reusable SMTP transport with path/bytes/stream attachments and in-memory ZIP support
# 1.2.13: updater integration test only; no library behavior changed
