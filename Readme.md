# JBLibs - python

Soubor pomocných knihoven pro python, changelog viz git změny

v1.3.11

[Logrotate](logrotate.md) provides typed audit, dry-run and guarded installation
without service restarts. `managed_fs.inspect_managed_path` inspects metadata
of large log files without reading their content.

F3 searches public labels and right-hand values by default. Choose
[`FilterScope.BODY`](c_menu.md#rozsah-f3) to ignore the right-hand value.
[Select searchable table fields](table.md#sloupce-pro-f3) with `search_columns`.

F3 now matches all words in any order, including [text outside the visible column width](c_menu.md#výběr-stránkování-filtr-a-checkboxy). Use re: for regular expressions.

For [tables in menus](table.md#stránkovaná-tabulka), put the column heading in
the list immediately before the data and the actions below it. With
`select(itemsOnPage=N)`, set `still=True` on these fixed items. The footer
shows the page and visible range when the results span multiple pages.

Opt-in [menu idle exit](c_menu.md#ukončení-nečinného-menu) uses a root policy
and an explicit safe state for every open menu. Dirty editors, prompts and
running actions keep their state. Idle exit uses the existing exit hooks,
including a veto without replaying onEnterMenu. Configuration snapshots reuse
`helper.config_values()`, the same serialization used by save_config.

F5 data reload uses optional `c_menu.onRefresh()`; ordinary repaint/navigation
does not invoke it. `input.select(..., refreshItems=provider)` can replace its
items on F5 while retaining the current filter and clamping the current page.
Without a provider F5 keeps its existing `menuRecycle` / `onShowMenu()` /
`onShownMenu()` lifecycle, including any data reads owned by those hooks.

`c_menu`, menu input and formatting also support native Windows consoles.
Ubuntu remains the primary platform: its termios/PTY implementation is retained.
Windows maps msvcrt keys to the same CSI/SS3 public sequences through
`term_windows.py`; it does not emulate Unix account/system administration.
Unix account helpers report unsupported use on Windows rather than inventing
Windows account semantics. Server administration modules remain Linux-only.
Required UI dependencies are `psutil` and `bcrypt`. Use Python 3.10 or newer.

[Rozhodovací mapa knihovny](docs/README.md) pomůže vybrat společné rozhraní
podle úlohy a platformy. [Mapa modulů a jejich kontraktů](MODULES.md)
slouží k dohledání dokumentace a zdroje podle názvu modulu.

Úplná [příručka menu](c_menu.md) obsahuje všechny hooky a jejich pořadí,
návraty `False`/`None`/`onSelReturn`, předávání objektů do podmenu, společný
aplikační derivát, záhlaví, barvy, položky i stránkovaný výběr s F3/F5.

[Příručka terminálových tabulek](table.md) popisuje `render_table_rows()` pro
položky menu a `render_table()` pro výpis. Obsahuje definici sloupců, barvy,
šířky, zarovnání a příklad napojení na `c_menu_item`.

`input.select_check()` provides a shared ordered checkbox selection over
`select()`, with save, clear and ESC cancellation. `c_service` accepts explicit
dotted systemd unit names such as `php8.2-fpm.service`. Use the shared
`available_service_actions()` and `run_service_action()` for menus that need
consistent lifecycle choices and state verification.

SSH security: locale-independent effective sudo probes distinguish verified policy denial from unknown/error.

Local Samba passdb supports either global Unix password sync setting via explicit root-local mode; backend diagnostics and batched account inventory.

Local Samba passdb lifecycle: explicit create/password update/delete for ordinary local system users; see [samba_passdb.md](samba_passdb.md). Optional Unix password hooks retain the previous lock state and report partial results.

`session_ack.build_ssh_ack_commands()` renders advisory copy/paste commands for a fresh SSH transport, with real ports, non-loopback IPv4/IPv6 addresses, optional current endpoint preference and caller-selected authentication paths. It disables multiplexing, adds sudo for non-root, and never executes SSH or changes ACK validation. `getInterfaces()` preserves its legacy single-address fields and additionally exposes `ipv4_addresses`/`ipv6_addresses`.

Menu information rows use `c_menu_item(text)` without a shortcut. Disabled actions no longer show an automatic OFF marker; the application supplies the actual concise status. Dynamic menu sizing is unchanged. `select()` additionally accepts choice-less `c_menu_item(text)` information rows alongside `select_item` choices; those rows participate in filtering but cannot be returned as an accepted choice. `systemUserManager.set_user_primary_group` changes an explicitly confirmed local primary GID with identity and membership verification; standard usermod home ownership effects apply.

## Povinná konfigurace hostitelské aplikace

Aplikace, která používá `initLogging()`, `getLogger()` nebo importuje
`c_menu`, musí mít importovatelnou konfiguraci logování. Kořen projektu
se složkou `libs/` musí být v importní cestě Pythonu. V novém projektu
nastav v souboru `libs/app/cfg.py` neprázdnou absolutní cestu.

```python
LOG_DIR: str = "/var/log/moje_aplikace"
```

`initLogging()` nejdřív zkouší importovat `libs.config` ze staršího souboru
`libs/config.py`. Při úspěšném importu má tento modul přednost a musí také
obsahovat platné `LOG_DIR`. Na `libs.app.cfg` se přechází pouze při
`ImportError`. Chybějící hodnota v úspěšně importovaném `libs.config` tento
přechod nevyvolá.

Setup má vytvořit `LOG_DIR` před prvním importem, který inicializuje
logování. Vlastníka a práva nastav podle účtu, pod kterým aplikace běží, aby
mohl vytvářet a rotovat logy. Použij adresář aplikace mimo checkout a
submodul. Pokud při prvním spuštění chybí oba konfigurační moduly i
výchozí adresář `log` vedle spouštěcího skriptu, současný helper může po
vytvoření adresáře skončit chybou při přístupu k `cfg.LOG_DIR`. Již
existující adresář tento problém může zakrýt.

Po setupu spusť rychlou kontrolu z kořene nového projektu v čistém venv
s nainstalovanými závislostmi. Spusť ji pod stejným účtem jako aplikaci.

```bash
python - <<'PY'
from pathlib import Path
from uuid import uuid4

from libs.app.cfg import LOG_DIR
from libs.JBLibs.c_menu import c_menu
from libs.JBLibs.helper import getLogger

marker = f"jblibs-logging-smoke {uuid4()}"
getLogger("smoke").warning(marker)
log_file = Path(LOG_DIR) / "app.log"
assert marker in log_file.read_text(encoding="utf-8"), log_file
PY
```

## Paged selection

`input.select(..., itemsOnPage=25)` opts into paging. PgUp/PgDn stop at the
first and last pages. For a single page they cycle through selectable items.
Home/End jump to the first/last page. F3 searches the uncolored, trimmed
labels of ordinary rows using a case-insensitive regular expression. An empty
filter clears it. Cancel and invalid patterns preserve the current filter.
F5 refreshes the list. The original shortcuts and data stay with their rows.
The default `itemsOnPage=0` shows the full list.

## Systemd recovery

`systemdService.c_unit.resetFailed()` provides a narrow verified wrapper for `systemctl reset-failed`. It is idempotent when the unit is not failed, performs no start/stop/enable/disable or unit-file mutation, and returns success only after raw `ActiveState` read-back has left `failed`.

## Managed filesystem transactions

`managed_fs` provides bounded snapshots, symlink-safe parent traversal, atomic regular-file replacement, explicit directory ensure and exact rollback for one managed leaf. Rollback of a path that was originally missing removes only that leaf and refuses recursive directory deletion. This is the reusable filesystem mutation boundary for Desired-State consumers; it does not provide arbitrary tree mirroring or shell execution.

## System-user lifecycle

`systemUserManager.create_locked_system_user()` creates only a brand-new account at an explicit absent home path, with an explicit shell and a locked Unix password from the first `useradd` call. Existing accounts are never adopted. `remove_system_user()` is idempotent for a missing account, refuses UID0, requires the live passwd home to match the caller-provided expected home, rejects symlinked home removal and uses argv-only `userdel`. These primitives intentionally do not own SSH keys, CIDR policy, TTL or application-specific account naming.
`systemUserManager.expire_system_user()` is the fail-safe whole-account disable primitive for temporary/recovery accounts. It uses `usermod --expiredate 1`, not password lock, so public-key or other non-password authentication cannot keep the account usable after revocation starts. Missing accounts are already converged and UID0 is refused.
`systemUserManager.terminate_system_user_sessions()` is the reusable active-session cleanup companion for short-lived accounts. It attempts `loginctl terminate-user` first so the login session cgroup is stopped, then terminates and verifies all remaining processes owned by the account UID with TERM/KILL fallback. Missing users are converged, UID0 is refused, argv-only subprocess calls are used and surviving processes fail closed.

## System-user groups

`systemUserManager.get_user_groups()`, `ensure_user_group()` and `remove_user_group()` provide one generic idempotent system-user group boundary for higher-level managers. They validate user/group existence, include the primary group in inspection, use argv-only `usermod`/`gpasswd` mutation, return whether a mutation occurred, and refuse implicit removal of the primary group.

## Transactional authorized_keys

`ssh_authorized_keys` provides a reusable public-key-only mutation boundary for higher-level guarded workflows. It captures a bounded exact `authorized_keys` snapshot, validates and atomically appends requested public-key lines without removing externally managed recovery keys, and can restore the exact previous file state during rollback. `.ssh`/`authorized_keys` symlinks are rejected; output permissions are never broadened. No private-key API exists in this module.

`ssh_security.parse_authorized_key_line()` is the shared read-only parser used to validate one public `authorized_keys` line before mutation.

## SSH login history

`ssh_login_history.get_ssh_login_history()` provides bounded read-only SSH authentication history for one exact username. It prefers `journalctl` (`ssh.service` + `sshd.service`) and fills missing history from `/var/log/auth.log` rotations, including gzip rotations. Returned events contain only normalized timestamp, username, source IP/port, authentication method, accepted/failed result and backend; raw log lines, key fingerprints and credential material are not exposed. Accepted events are the default; failed attempts are opt-in. The parser supports IPv4/IPv6, legacy syslog timestamps and ISO/RFC3339 timestamps for Ubuntu 18-compatible fallback as well as newer journald systems.

## Desired-State Core

`desired_state` provides a reusable, mutation-free desired-state core: strict typed document parsing, all/device/regex target matching, named text/base64/external-reference resources, capability handler registration and deterministic `Plan`/`Change` generation for dry-run/diff consumers. Unknown document fields and unknown capabilities fail closed. The core itself never performs remote shell execution and does not own Hub/database policy.

`desired_state.legacy_v1` preserves the structural part of the historical 2025 `cfg_agent_executor` prototype (`*a`, `**device`, `??/regex/i`, instruction tokens and `__res__` base64 resources) as an explicit legacy parse layer. Legacy opcodes remain opaque until translated by a versioned compatibility mapper; historical ambiguity is not embedded into the new typed core. See `desired_state.md`.

Compatibility: the existing `term.sleep_ms` re-export remains available to terminal consumers even though the key decoder no longer uses it.

## Terminal key framing

`getKey()` reads one complete ANSI CSI/SS3 key without consuming subsequent queued keys. SS3 cursor keys are normalized to CSI, F5 and registered function keys remain supported, and the standalone ESC ambiguity window is 350 ms. Unknown or incomplete escape tokens do not reset menu selection or trigger shortcuts. Ordinary input does not wait for an escape timeout.

## Managed SFTP CIFS availability invariant

SFTP SambaVault má jeden globální reconcile kontrakt pro runtime Apply i post-boot recovery. Autoritou je přesná množina app-owned CIFS položek ve finálním `/etc/fstab`; úspěch vyžaduje stejnou množinu živých `/proc/mounts`. Chybějící mounty se bezpečně obnoví pouze přes prázdné underlying targety, stav se po každém mount/umount čte zpět a neočekávané/stale managed mounty failují bez tichého přemountování. Apply po úspěchu i po chybě provádí availability reconcile, takže restart Samby nesmí nechat původně unchanged SFTP pointy odpojené.

## Fresh SSH acknowledgement through sudo

`session_ack.current_session_info()` still prefers the current process environment. If `sudo` removed `SSH_CONNECTION`, runtime acknowledgement may recover `SSH_CONNECTION`/`SSH_TTY` from the actual Linux `/proc` parent chain, but only when that same ancestry reaches a real `sshd` or `sshd-session` process. Explicit test/provided environments never use this fallback. This preserves the fresh-transport guard while allowing the intended `ssh ... "sudo sys_apps ssh-ack TOKEN"` workflow on systems whose sudo policy does not retain SSH variables.

## SSH port resolver

`ssh_security.get_ssh_ports()` reads the effective global SSHD configuration through read-only `sshd -T` and returns validated configured listen ports. `get_ssh_port()` returns the primary port. Consumers should reuse this resolver for UI/status and command generation instead of duplicating SSH port detection.

## SSH locked-password audit

U zamčeného Unix účtu samotné `passwd -S` vrací jen stav `L/LK` a neříká, zda za lockem stále existuje password hash. `ssh_security.password_state()` proto jen pro tento nejednoznačný stav doplní read-only NSS dotaz `getent shadow <user>` a okamžitě ho redukuje na boolean `has_password`; obsah shadow hashe se nevrací ani neloguje. Tím audit i SSH security wizard správně rozliší `LOCK + uložené heslo` od `LOCK bez hesla`.

## SSH TOTP/PAM audit

Read-only SSH security audit follows PAM `@include`, `auth include` and `auth substack` chains from `/etc/pam.d/sshd`. Google Authenticator found as `auth required` or `auth requisite` is reported separately as globally required SSH TOTP, so legacy deployments that keep `pam_google_authenticator.so` in `common-auth` are not mistaken for PAMOFF. Effective SSH state also exposes `UsePAM`, so consumers can only treat PAM TOTP as enforced when PAM is actually active in sshd.

## SFTP / Samba remount recovery

Samba konfigurace se před reload/restart ověřuje přes `testparm -s`. Pokud po běžném `reload smbd + smbcontrol close-share` skutečný managed CIFS remount stále selže, provede se právě jeden plný restart `smbd` a znovu se připojí jen dosud nenamountované dotčené targety. Moderní systémy tedy zůstávají na šetrném reloadu, starší Samba dostává recovery až po reálném selhání remountu.

## SSHD managed configuration / SFTP compatibility

Sdílený modul `sshd_config.py` volí backend podle skutečně aktivní a přes `sshd -t` platné konfigurace. Pokud hlavní `sshd_config` globálně načítá `sshd_config.d/*.conf`, SysApps používá výhradně samostatné drop-iny. Pokud aktivní Include chybí, používá legacy fallback: jednoznačně označený `# BEGIN/END SysApps managed SSHD: <id>` blok v hlavním `sshd_config`, vložený před první `Match`. Jakmile se Include stane aktivní, další Apply blok z main configu odstraní a policy přesune do drop-inu. Tím nové systémy neztrácejí modulární konfiguraci a starší instalace bez aktivního Include (např. OpenSSH 7.6 / Ubuntu 18.04) zůstávají kompatibilní.

Backend také poskytuje transakční snapshot/restore, `sshd -t`, effective `sshd -T -C` a capability detekci názvu keyboard-interactive direktivy (`KbdInteractiveAuthentication` vs. `ChallengeResponseAuthentication`). Pro per-user Match pravidla musí volající použít `match_scope=True`: OpenSSH 7.6 dovoluje první direktivu v Match, druhou pouze globálně. Pokud `sshd -T -C` vypíše oba klíče, rozhoduje efektivní `kbdinteractiveauthentication`, nikoli OR s globální hodnotou `challengeresponseauthentication`. SFTP používá stejnou vrstvu; nevlastní paralelní backend.

Starší SFTP bloky ve formátech `# BEGIN/END SYS_APPS SFTP <user>` a `# BEGIN/END SysApps SFTP user: <user>` jsou rozpoznávány společnou vrstvou. Vnořený aktuální SSH blok je hlášen jako pending; jeho explicitní Apply ho oddělí od vnějšího SFTP bloku. Teprve poté lze SFTP Apply převést starý blok na aktuální formát nebo drop-in. Odstranění vnějšího bloku s vnořenou politikou, křížené, duplicitní a neuzavřené značky jsou odmítnuty. Update sám živý sshd_config nemění.

## ssh_security

Read-only audit umí kromě počtu načíst i jednotlivé položky skutečného `authorized_keys`: typ klíče, SHA256 fingerprint, comment, options a původní public řádek. Nečte ani nevystavuje žádný private key.

## systemUserManager

Managed SSH key Include používá skutečný home systémového uživatele z passwd databáze, takže správně zapisuje i root do `/root/.ssh/authorized_keys`.

Doplněné bezpečné lock/unlock Unix hesla přes `passwd -l/-u`; lock nemaže SSH klíče ani nemění sshd `PasswordAuthentication` policy. Změna hesla u zamčeného účtu zachová stav LOCK, takže odemknutí zůstává explicitní akcí.

## ssh_security

Read-only audit administrátorských SSH účtů: UID0/sudo, počet autorizovaných klíčů, stav hesla, Google Authenticator/PAM a efektivní `sshd -T -C` konfigurace. Nečte ani nevypisuje TOTP secret.

## session_ack

Sdílený one-shot fresh-SSH acknowledgement guard pro chráněné systémové změny. Ukládá pouze hash tokenu a metadata SSH relace; umí navíc ověřit konkrétního SSH uživatele i přes `sudo` (`SUDO_USER`).

## c_menu

Knihovna pro tvoření interaktivních a dynamických menu

**Aktuální info v komentářích knihovny:**

[dokumentace](c_menu.md)

**Příklad menu:**

![1730976011565](image/Readme/1730976011565.png)

## systemdService

Správa UNIX systemd service a timer, aktuální vlastnosti v komentářích knihovny

[dokumentace](systemdService.md)

## helper

Různé funkce, více viz komentáře knihovny

Správa textů jazyků [dokumentace](helper.md) aktuální verze jsou v knihovně

## term

Knihovna pro ANSI ovládání terminálu a vstup z něj

Více viz komentáře v knihovně

## input

Základní vstupy z klávesnice, jako heslo, obecný input, anyKey, confirm, select a sdílená interaktivní `terminal()` konzole s readline editací, dynamickým `header/footer`, statickým `title`, deklarativním prefix command dispatch včetně dynamické help metadata, kontextem callbacků, historií oddělenou podle konzole a volitelnou persistencí.

`c_menu` callable akce, `select()` a `confirm()` po přijetí platné volby okamžitě vypíšou stav zpracování, aby uživatel neopakoval vstup během pomalejší akce. Výchozí text používá `{value}`; podporovaný je i alias `%v%`. Prázdný `processingText=""` feedback vypne.

`edit_ip_cidr_list()` je sdílený editor seznamu IPv4/IPv6 adres a CIDR: položky se přidávají/mažou jednotlivě, Save vrací normalizovaný tuple, samostatné adresy se převádějí na `/32` nebo `/128`, CIDR na kanonickou adresu sítě a duplicity se odstraňují. Helper nic sám neukládá.

Víc v komentářích knihovny

## fs_utils

`lsblkDiskInfo.isSystemDisk` rozpoznává systémovou partition i její rodičovský disk podle child stromu a mountpointů `/`, `/boot` nebo `/boot/efi`.

`lsblk_list_disks()` podporuje také starší util-linux bez sloupců `MOUNTPOINTS` nebo `PTUUID`; singular `MOUNTPOINT` normalizuje a chybějící whole-disk PTUUID read-only doplní přes `blkid`.

## fs_helper

Knihovna pro práci se souborovým systémem, interaktivní výběr souborů/adresářů v terminálu.
Více viz [dokumentace](Readme_fs_helper.md)
