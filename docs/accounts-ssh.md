# Unix účty, SSH a Samba

Rozhraní v této příručce jsou určená pro správu linuxového hostu.
Nativní Windows aplikace nad JBLibs mohou používat konzolové menu
a [generátor klientského SSH příkazu](../session_ack.md). Správa účtů,
sshd, PAM a passdb má předpoklady uvedené u příslušného serverového API.

## Základní životní cyklus účtu a skupin

[systemUserManager](../systemUserManager.py) vlastní obecné Unix operace.
Volající vybírá ověřený účet a drží aplikační pravidla pro vlastnictví,
správce, současné relace a potvrzení operace.

| Rozhraní | Účinek a výsledek |
|---|---|
| `get_user_groups(username)` | Zjistí skupiny účtu. Návratový typ je `tuple[str, ...]`. |
| `ensure_user_group(username, group_name)`, `remove_user_group(username, group_name)` | Idempotentní nastavení členství v doplňkové skupině. Obě vrací příznak skutečné změny. Pro primární skupinu použij samostatné rozhraní. Chyby signalizuje `SystemUserGroupError`. |
| `set_user_primary_group(..., expected_uid=..., expected_gid=..., expected_target_gid=...)` | Před změnou ověřuje identitu lokálního uživatele a obou skupin a po změně ověřuje členství. Volající posuzuje i dopady standardního `usermod` na vlastnictví v home. |
| `create_locked_system_user(username, home=..., shell=..., comment=...)` | Vytvoří účet se zamčeným Unix heslem od začátku. Požaduje nový účet a neexistující domovský adresář. |
| `expire_system_user(username)` | Expiruje celý účet. Tato operace se používá pro ukončení platnosti přístupu, včetně účtů s veřejným klíčem. |
| `terminate_system_user_sessions(username, grace_seconds=...)` | Po expiraci ukončí existující relace a ověří procesy pod UID. Částečný cleanup je důvod k dalšímu bezpečnému pokusu. |
| `remove_system_user(username, expected_home=..., remove_home=...)` | Ověří původně očekávaný home a odebere uživatele, volitelně i jeho home. Chybějící účet je idempotentní stav. Chyby životního cyklu signalizuje `SystemUserLifecycleError`. |

U dočasných účtů může spotřebitel složit expiraci, ukončení relací,
odebrání přístupových údajů a smazání účtu v tomto pořadí. Pomocníci
expirace a cleanupu odmítají UID 0. Pouhý lock Unix hesla má samostatný
význam a přihlášení pomocí klíče spravuje SSH politika.

Historické aplikační menu používá `sshMng`, `sshUsers`, `sshUser`
a `listKeyRow`. `sshUsers.refresh()` a `sshUser.refresh()` načtou stav
pro menu. `listKeyRow` drží stabilní uživatelskou a klíčovou identitu
spolu s příznakem zapojení. Volby pro generování, import, práci se
spravovanými soubory klíčů, heslo, shell, sudo a správu uživatele
se opírají o existující `sshMng`. Při změně hesla pomocník zachovává
předchozí stav zámku, pokud byl účet zamčený. Přímé operace se
spravovanými veřejnými klíči používají následující modul.

## Read-only audit

[ssh_security](../ssh_security.py) vrací strukturovaná pozorování.

- `effective_sudo()` je třístavové. `True` je úspěšný výpis politiky,
  `False` přesné odmítnutí dotazovaného účtu a `None` nedostupný nebo
  nejednoznačný výsledek. Členství ve skupině slouží jako samostatný údaj.
- `password_state()` vrací `PasswordState`, tedy zobrazený kód,
  přítomnost hesla a zámek. Při nejednoznačném stavu locku se z NSS
  dohledá pouze příznak existence hashovaného hesla. Výsledek neobsahuje
  hodnotu hashe.
- `totp_state()` rozlišuje instalaci modulu, uživatelský stav a použití
  v PAM pro SSH. Vyžadování TOTP vyhodnocuj společně s `use_pam` v
  `sshd_effective()`. Tento způsob pomáhá rozlišit připravené TOTP,
  globálně vyžadované PAM ověření a vypnutý PAM.
- `get_ssh_ports()` vrací ověřené efektivní porty z globálního nastavení,
  `get_ssh_port()` vybírá primární hodnotu. `sshd_effective()` sleduje
  parametry pro konkrétního uživatele, zdrojovou adresu a host přes
  efektivní konfiguraci. Podobnou vlastní sondou by se snadno ztratil
  dopad podmínek `Match`.
- `admin_usernames()` a `inspect_admin_accounts()` slouží k inventuře
  správců. `AdminAccountState` sdružuje UID, sudo, stav klíčů, hesla,
  TOTP a efektivní SSH nastavení.
- `parse_authorized_key_line()`, `list_authorized_keys()` a
  `authorized_key_count()` posuzují veřejné klíče. `AuthorizedKeyEntry`
  rozlišuje platnost, typ, fingerprint, komentář, volby a číslo řádku.
  Nástroje pro přehled pracují s veřejnými záznamy.

[ssh_login_history](../ssh_login_history.py) vrací omezenou n-tici
`SshLoginEvent` pro jedno jméno. Výsledek je od nejnovějšího a obsahuje
čas, uživatele, zdrojové IP a port, metodu, výsledek a backend.
Výchozí výběr zahrnuje úspěšná přihlášení. `include_failed=True`
přidá zamítnuté pokusy. Přednost má journald. Podle počtu záznamů se
výsledek doplní z rotovaného auth.log a zbaví duplicit.
`parse_journal_line()` a `parse_auth_log_line()` vracejí normalizovaný
záznam nebo `None`. Zobrazení přebírá datový model bez surových logů.

## Spravované veřejné klíče

Pro import z jbssh otevřete v detailu uživatele volbu **i**.
`sshMng.import_certificate(username)` používá dva samostatné vstupy.

1. Zadejte místní název bez přípony, například `moje_pc`. Platí písmena
   A–Z a a–z, číslice, podtržítko a pomlčka. Samotné `q` zadání zruší.
2. Vložte celý jednořádkový veřejný klíč OpenSSH z volby **c** v jbssh
   nebo obsah souboru `.pub`. Komentář za klíčem je volitelný.

Před zápisem se ověří formát, totožnost účtu a cílový adresář.
Import vytvoří v `~/.ssh/sshManager` soubor `moje_pc.pub` a interní
značku `moje_pc` pro položku **PUB**. Značka neobsahuje soukromý klíč.
Existující soubor včetně neúplného páru nebo odkazu zůstane beze změny.
Při úspěchu funkce vrací `None`, jinak text chyby nebo zrušení.
Povolení přístupu přes `authorized_keys` je samostatná akce v detailu klíče.


[ssh_authorized_keys](../ssh_authorized_keys.py) řeší atomickou aditivní
správu jednoho `authorized_keys` podle domovského adresáře z NSS.

1. `snapshot_authorized_keys(username)` pořídí bezpečný a omezený
   `AuthorizedKeysSnapshot` pro obnovu. Zahrnuje existenci souboru a
   adresáře, obsah, vlastníka a práva.
2. `ensure_authorized_keys(username, public_lines)` přidá chybějící
   validované veřejné řádky a vrátí právě doplněnou n-tici. Prázdná n-tice
   znamená, že nebylo potřeba nic přidat. Komentáře, volby a cizí záznamy
   zůstávají zachované.
3. `restore_authorized_keys(snapshot)` obnoví uložený stav při chybě
   vyšší transakce. Volající má při použití snapshotu chránit souběžné
   změny jiných správců.

Symbolické odkazy v místě souboru nebo adresáře jsou odmítnuté.
Referenční operace ponechává práva v mezích potřebných pro SSH,
případné selhání hlásí `AuthorizedKeysError`.

## Spravovaný sshd a potvrzení změny

[sshd_config](../sshd_config.py) sdílí backend pro per-user a další
spravované fragmenty. Rozhodnutí mezi global Include a blokem
v hlavním souboru vychází ze skutečné konfigurace a validace parserem
sshd. Hranici vlastnictví určuje stabilní `policy_id` a vlastní název
drop-inu. Při přechodu na aktivní globální Include přejde spravovaný
blok v dalším výslovném Apply na drop-in.

| Rozhraní | Použití |
|---|---|
| `SshdConfigPaths`, `detect_sshd_config_backend()` | Cesty a zjištění aktivního backendu, včetně možnosti izolovaného testu. |
| `managed_config_matches()` | Pozorování, zda spravovaný fragment odpovídá očekávanému stavu. |
| `apply_managed_config()`, `remove_managed_config()` | Změní spravované soubory a ověří syntaxi. Vrací `ManagedMutation` s předchozími snapshoty. Při vlastní chybě provede obnovu. |
| `validate_sshd_config()`, `effective_sshd_values()` | Validace syntaxe a efektivní hodnoty konkrétního připojení. Volající ověřuje vlastní požadované nastavení a spravuje případný reload služby. |
| `detect_keyboard_interactive_directive(..., match_scope=True)`, `keyboard_interactive_enabled()` | Zjistí fungující direktivu pro použitý scope a vyhodnotí skutečné efektivní nastavení bez odhadování verze OpenSSH. |
| `snapshot()`, `restore()`, `restore_mutation()` | Obnova při navazujícím selhání nebo neúspěšné verifikaci. Aplikační workflow rozhoduje, kdy ji spustit. |
| `legacy_sftp_markers()` | Staré SFTP značky pro rozpoznání a výslovnou migraci. Chybné nebo překřížené značky jsou důvodem k odmítnutí změny. |

Typ chyby modulu je `SshdConfigError`. Pro potvrzení změny z nové
autorizované SSH relace nabízí [session_ack](../session_ack.md)
jeden sdílený kontrakt. `build_ssh_ack_commands()` sestaví z ověřených
adres a portu kopírovatelný klientský příkaz. Pro relaci s již
provedeným přihlášením zůstává samostatný vzdálený potvrzovací příkaz.
Policy o tom, kdy je nové přihlášení nutné, vlastní aplikace.
`current_session_info()`, `create_pending_ack()`, `acknowledge_pending()`
a příslušná kontrola/úklid pracují s jednorázovým potvrzením a
identitou skutečné relace.

## Běžný lokální Samba účet

[samba_passdb](../samba_passdb.md) má vlastní referenci pro standalone
passdb. `inspect_backend()`, `list_account_uids()` a `inspect_account()`
slouží k diagnostice. `create_account()`, `change_password()` a
`delete_account()` ověřují lokální identitu a stav passdb.
Unix heslo a Samba heslo jsou samostatné evidence, které potřebují vlastní
výsledky a kontrolu. Aplikační servisní účet SambaVault patří správě
[SFTP](sftp.md).
