# Mapa JBLibs

Mapa pokrývá produkční Python moduly JBLibs. U každého uvádí vstupní API,
odpovědnost a hranici, kterou má při použití dodržet volající. Přesné
signatury, návratové typy a výjimky jsou ve zdroji. Podrobnější provozní
kontrakty jsou v [AGENTS.md](AGENTS.md) a v odkazovaných příručkách.
[Rozhodovací mapa a úplný rozcestník příruček](docs/README.md)
pomůžou vybrat API podle potřeby a cílové platformy.

## Terminál, vstup, lokalizace a formátování

Explicitní obnova dat patří do `c_menu.onRefresh()` (F5). Stránkovaný i běžný
`input.select()` přijímá volitelný `refreshItems` provider. Tím spotřebitel obnoví
svůj sdílený snapshot bez vlastní obsluhy kláves nebo dalšího refresh menu.
Úplný [kontrakt menu](c_menu.md) pokrývá lifecycle/hooky, návratové hodnoty,
všechny parametry položek, přenos `data` do `_mData`, společný derivát a záhlaví.
Pro dlouhé seznamy použij `select(itemsOnPage=N)`. [Stránkovaná tabulka](table.md#stránkovaná-tabulka)
ukazuje, jak na každé stránce ponechat záhlaví, sekci a akce pomocí `still=True`.
[Rozsah F3](c_menu.md#rozsah-f3) řídí `FilterScope` v `c_menu` i `select`.
[Výběr hledaných sloupců](table.md#sloupce-pro-f3) patří do `render_table_rows`.

`term_windows.py` je nativní Windows backend pro `term.py`: mapuje konzolové
klávesy na stejné CSI/SS3 hodnoty jako Ubuntu a řídí pouze Windows konzoli.
Unixová větev termios zůstává samostatná. Systémová správa serverů zůstává Linux-only.

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [c_menu.py](c_menu.py) | Základ terminálových aplikací a podmenu. `c_menu`, `c_menu_item`, `c_menu_block_items`, `c_menu_title_label` skládají obrazovku, navigaci a údaje položek. Potomci používají hooky jako `onEnterMenu` a `onShowMenu`. Callback vrací `onSelReturn` pro úspěch, chybu a chování po návratu. Hlášku před spuštěním práce nastav přes `processingText`. Volitelné `idleExitCheck` ukončí relaci jen s výslovným `idleExitSafe` všech otevřených menu. Viz [c_menu.md](c_menu.md). |
| [input.py](input.py) | `select` a `select_item` pro jednu volbu, `select_check` a `SelectCheckResult` pro dočasný vícenásobný výběr. Esc v checkbox dialogu vrací `None`, Clear mění draft, Save vrací výsledek, aplikace vlastní jeho uložení. `confirm`, `get_input`, `get_pwd_confirm`, `get_port`, `inputCliSize` obsluhují formuláře. `edit_ip_cidr_list` a `normalize_ip_cidr` pracují s adresami, `selectDir` a `selectFile` s cestami. `terminal`, `terminal_command`, `terminal_context` poskytují textový příkazový režim, který používá i UART tester. |
| [term.py](term.py) | `TerminalKey`, `getKey` a `c_menu.keyBind` pro speciální klávesy. `text_color` s `en_color`, `text_inverse`, `text_remove_terminal_ASCII_ESC` pro vzhled a práci s obarveným textem. `cls`, uložení/obnovení kurzoru a režimu vstupu pro životní cyklus obrazovky. `print_processing_status` pro práci spuštěnou při zobrazení menu. Řídicí sekvence generuje tato vrstva. |
| [table.py](table.py) | `render_table_rows` vrací zarovnané řádky včetně hlavičky a největší viditelnou šířku. `render_table` stejné řádky spojí pro výpis. `TableField` definuje hlavičku, formát, callback pro vzhled, šířku a zarovnání sloupce. Příklady a výběr rozhraní jsou v [příručce tabulek](table.md). |
| [helper.py](helper.py) | `setLng` a `loadLng` načtou výchozí slovník a dynamický překlad modulu. `initLogging`, `getLogger`, `getMyLog` řeší logování, `getConfigPath`, `load_config`, `save_config`, `config_values` a `parse_ini_value` konfiguraci, `getAssetsPath` prostředky. `getInterfaces` zachovává původní pole a doplňuje seznamy adres. `getListeningPorts` sleduje listen sockety, `getUserList` a pomocné funkce řeší inventuru uživatelů. `run`, `runGetStr`, `runGetObj` a `runRet` mají odlišné návratové kontrakty. Viz [helper.md](helper.md). |
| [lng/](lng/) | Balík knihovních textů. Modul importuje `lng/default.py` a volá `loadLng()`, překlad stejné sady klíčů žije v `lng/<locale>.py`. Podaplikace má vlastní balík překladů se stejnou konvencí. Technické hodnoty a identifikátory lokalizace nemění. |
| [format.py](format.py) | `strTime` / `strTimeUSec` pro časové hodnoty, `bytesTx` / `bytesVal` a `cliSize` pro velikosti, `dateTimeFormat` pro datum a čas, `currencyTx` pro částky. Použij odpovídající reprezentaci a její jednotky, zejména MiB oproti bajtům. |
| [jbjh.py](jbjh.py) | `JBJH` pro validaci a převod typů a mezí. Rozlišuj kontrolu, převod a ořez hodnot podle signatury. Viz [jbjh.md](jbjh.md). |

## Soubory, disky, swap a zálohy

Pro rotaci aplikačních logů použijte [logrotate.py](logrotate.md): typovaný
`LogrotatePolicy`, audit konfliktů a kapacity, dry-run a atomický Apply bez
restartu služby. `managed_fs.inspect_managed_path` poskytuje metadata velkých
souborů bez načítání obsahu; nenahrazuje rollback snapshot.

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [fs_helper.py](fs_helper.py) | `getDir` a `c_fs_itm` pro seznam položek, `fs_menu` a `e_fs_menu_select` pro procházení a výběr s filtrováním, stránkami a volbou skrytých souborů. Formulář může použít přímo `input.selectFile` nebo `selectDir`. Viz [Readme_fs_helper.md](Readme_fs_helper.md). |
| [managed_fs.py](managed_fs.py) | Spravovaný soubor či adresář. `snapshot_managed_path`, `ensure_managed_file`, `ensure_managed_directory` a `restore_managed_path` pracují s `ManagedPathSnapshot` a `ManagedFsError`. Otevírání rodičů odmítá symlinky, snapshot je omezený, náhrada souboru je atomická a rollback se týká jediného prvku. Odstranění neprázdného adresáře není součástí tohoto API. |
| [archive_backup.py](archive_backup.py) | `create_directory_backup` pro archiv adresáře s volitelným šifrováním, `list_directory_backups` pro přehled, `verify_archive` pro kontrolu a `read_encrypted_member` pro jediný soubor do paměti, `get_backup_stats` pro souhrn už uložených archivů. Výsledky jsou `DirectoryBackupResult` a `BackupStats`. Volající vybírá zdroj a cílové úložiště a určuje, kdy archiv vytvořit. |
| [fs_utils.py](fs_utils.py) | `lsblk_list_disks`, `getDiskPathInfo`, `getPartitionInfo`, `getFsInfo` a další dotazy o blokových zařízeních. `lsblkDiskInfo` a `partitionInfo` rozlišují systémový disk, oddíly a aktivní mounty, takže volající může chránit systémové zařízení. `mountImageAsLoopDevice` a `setPartitionLabel` mění stav, `getLoopImgInfo` a `chkMountpointUsed` slouží ke kontrole. |
| [fs_smart_bkp.py](fs_smart_bkp.py) | `raw_backup` pro obraz zařízení, `smart_backup` pro strukturovanou zálohu, `restore_disk` pro obnovu. `c_bkp` vlastní layout, obrazy oddílů a ověření proti manifestu, `c_bkp_hlp` integritu souborů a pomocné kroky. Aplikace ověřuje identitu disku a mounty a potvrzuje přepis cíle. |
| [disk_shrink.py](disk_shrink.py) | `shrink_disk`, `post_shrink_partition_align`, `extend_disk_part_max` a `e2fsck` pro operace nad filesystemem a tabulkou oddílů. `get_block_size` je dotaz. Volající odpovídá za vhodný filesystem, offline stav zařízení a ověřenou zálohu. |
| [fs_swap.py](fs_swap.py) | `getListOfActiveSwaps`, `swapIsActive` a `getCurMemInfo` pro zjištění stavu. `swap_mng` vytváří, odstraňuje nebo mění velikost swap souboru, `modifyFstabSwapEntry` spravuje jeho trvalý zápis. |
| [fs_swap_nfo.py](fs_swap_nfo.py) | `collect_processes` a čtení `/proc` pro rozpad využití swapu podle procesů. `print_table` a `print_json` jsou výstupní adaptéry. Pro spotřebitele dat je vstupem kolekce procesů. |

## Host, služby, UART a další integrace

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [systemdService.py](systemdService.py) | `c_unit`, `c_service`, `c_timer` a jejich status typy pro existenci, stav, jednotkové soubory a lifecycle. `ServiceAction`, `available_service_actions` a `run_service_action` sdílejí nabídku a ověření operace pro servisní menu. `resetFailed` mění pouze stav failed. Viz [systemdService.md](systemdService.md). |
| [machine_info.py](machine_info.py) | `c_machine_info.load_info` pro systémový přehled hostu. Pro síťový nebo diskový detail používej vlastníka dané oblasti z této mapy. |
| [uart_tester.py](uart_tester.py) | `runAs` je vstup pro integraci UART testeru, `main` a `build_arg_parser` pro samostatné CLI. `receiver_mode`, `transmitter_mode`, `serialGet`, `run_test` a `send_and_wait_for_response` vlastní sériový test. `parse_command`, `build_test_command` a `validate_test_params` sdílejí příkazový kontrakt. `transmiter_mode` je kompatibilní veřejný název. `pyserial` je volitelný import, při spuštění testu musí být dostupný. |
| [git.py](git.py) | Třída `git` s `check` a `update` pro obecnou obsluhu repozitáře. `update` mění checkout. SysApps updater vlastní přísnější výběr přesného release tagu a instalační kroky. |
| [mail.py](mail.py) | `SmtpSettings` pro validované nastavení, `MailAttachment` a `ZipItem` pro přílohy, `create_zip_attachment`, `build_message` a `send_message` pro sestavení a odeslání. `is_valid_mail_address` a `unique_addresses` sdílejí adresní pravidla. Viz [mail.md](mail.md). |
| [configurator.py](configurator.py) | `Configurator`, `c_sekce`, `c_row_parser` pro historickou sekční konfiguraci. Pro nový typovaný Desired-State dokument použij balík níže. Viz [configurator.md](configurator.md). |
| [JBEncode.py](JBEncode.py) | `JBEncode` pro kompatibilní kódování a dekódování existujícího formátu včetně Base64 reprezentace. Tajemství ukládej přes schválenou správu konfigurace a přihlašovacích údajů. Viz [JBEncode.md](JBEncode.md). |
| [__init__.py](__init__.py) | Kořen balíku a `__version__`. Při změně veřejného chování udržuj verzi balíku, README a případnou vlastní verzi modulu. |

## Účty, SSH a Samba

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [systemUserManager.py](systemUserManager.py) | `get_user_groups`, `ensure_user_group`, `remove_user_group` pro obecné skupiny. Pouze explicitní `set_user_primary_group` může změnit primární GID a ověřuje očekávanou identitu. `create_locked_system_user`, `expire_system_user`, `terminate_system_user_sessions`, `remove_system_user` skládají lifecycle dočasného účtu a odmítají UID 0 u cleanupu. `sshMng`, `sshUser`, `sshUsers`, `listKeyRow` obsluhují stávající interaktivní správu uživatelů a klíčů. [Import veřejného klíče](docs/accounts-ssh.md#spravované-veřejné-klíče) přes `sshMng.import_certificate` ukládá klíč bez aktivace přístupu. |
| [ssh_security.py](ssh_security.py) | Čtení stavu `get_ssh_ports`, `sshd_effective`, `effective_sudo`, `password_state`, `totp_state`, `inspect_admin_accounts`. `parse_authorized_key_line` a `list_authorized_keys` sdílejí parser veřejných klíčů. Stav sudo je třístupňový, nedostupný policy dotaz zůstává neznámý. |
| [ssh_authorized_keys.py](ssh_authorized_keys.py) | `snapshot_authorized_keys`, `ensure_authorized_keys`, `restore_authorized_keys` pro atomickou aditivní změnu veřejných klíčů a obnovu z přesného `AuthorizedKeysSnapshot`. Odmítá symlinky a zachovává cizí záznamy. |
| [sshd_config.py](sshd_config.py) | Jeden backend pro `apply_managed_config`, `remove_managed_config`, `managed_config_matches`, validaci a obnovu. Aktivní Include určuje drop-in; kompatibilní fallback spravuje označený blok před prvním Match. Detekce dostupných direktiv používá skutečný parser SSHD v příslušném scope. |
| [ssh_login_history.py](ssh_login_history.py) | `get_ssh_login_history` vrací omezený seznam normalizovaných `SshLoginEvent` pro přesný účet. Používá journald a podle potřeby auth.log, citlivé části původních řádků nepředává. |
| [session_ack.py](session_ack.py) | `current_session_info`, `create_pending_ack`, `acknowledge_pending` a související API pro potvrzení z nové SSH relace. `build_ssh_ack_commands` generuje příkazy z ověřených adres a portů a přijímá volitelnou cestu ke klíči na klientovi s PowerShellem. Viz [session_ack.md](session_ack.md). |
| [samba_passdb.py](samba_passdb.py) | `inspect_backend`, `inspect_account`, `list_account_uids` pro lokální standalone passdb. `create_account`, `change_password`, `delete_account` ověřují lokální identitu, chrání systémové účty a předávají heslo přes stdin. Viz [samba_passdb.md](samba_passdb.md). |

## SFTP a SambaVault

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [sftp/glob.py](sftp/glob.py) | Společné konstanty, názvy a adresáře SFTP. Z nich vycházejí ostatní moduly balíku. |
| [sftp/parser.py](sftp/parser.py) | `mountpointPerms`, `mountpointsPerms`, `createUserFromJson`, `createJson`, `check_config_valid`, `listActiveUsers` pro konfiguraci uživatelů a oprávnění. `uninstallUser` a hromadné varianty mění systémový stav. |
| [sftp/user.py](sftp/user.py) | `sftpUserMng` spravuje SFTP účet a jeho prostředí přes `create_user`, `delete_user`, `user_exists` a `getUserHome`. |
| [sftp/userGrps.py](sftp/userGrps.py) | Historické SFTP rozhraní pro skupiny. Obecné systémové skupiny spravuje `systemUserManager`. |
| [sftp/userCerts.py](sftp/userCerts.py) | `userCertsManager` pro SFTP evidenci a lifecycle souborů s klíči. Při správě spravovaných veřejných klíčů běžného účtu použij transakční `ssh_authorized_keys`. |
| [sftp/ssh.py](sftp/ssh.py) | SFTP konfigurace chrootu a účtu, `ensureJail`, `ensureSSHDir`, `validate_sftp_effective` a správa klíčů. Převody a ukládání SSHD konfigurace sdílí s `sshd_config`. |
| [sftp/mountPoint.py](sftp/mountPoint.py) | `sftpUserMountpoint` modeluje oprávnění, zdroj, cíl, životní cyklus mountpointu a kontroly cest. |
| [sftp/mountpoint_templates.py](sftp/mountpoint_templates.py) | `MountpointRecord`, `resolve_mountpoint_records`, `effective_mountpoint_records` pro vyhodnocení efektivního mapování před aplikací. |
| [sftp/mounts.py](sftp/mounts.py) | `mountpointsManager`, `write_fstab`, `remove_fstab` a `can_umount` pro správu SFTP mountpointů, skupin a odpovídajících záznamů fstab. |
| [sftp/sambaPoint.py](sftp/sambaPoint.py) | `smbHelp` spravuje SambaVault share, fstab a CIFS. `getManagedCIFSInvariant`, `assertManagedCIFSInvariant` a `reconcileAllManagedCIFS` vyžadují přesnou shodu spravovaných CIFS ve finálním fstab s živými mounty. Stejný kontrakt platí při Apply i po startu. |

## Desired-State

| Modul | Kdy jej použít a co garantuje |
|---|---|
| [desired_state/__init__.py](desired_state/__init__.py) | Veřejné importy typovaného parseru, modelu a plánovače. |
| [desired_state/parser.py](desired_state/parser.py) | `parse_document` a `parse_json` pro validaci kanonického schématu. Neznámá pole jsou chyba. |
| [desired_state/model.py](desired_state/model.py) | `DesiredStateDocument`, `TargetSelector`, `TargetBlock`, `Operation`, `ResourceStore`, `SourceLocation` a typované chyby. Model vybere operace pro konkrétní host a rozliší vložený zdroj od externí reference. |
| [desired_state/engine.py](desired_state/engine.py) | `HandlerRegistry`, `DesiredStateHandler`, `PlanContext`, `Planner`, `Plan` a `Change` pro deterministický návrh změn a jejich rizik. Spuštění změn, ověření, rollback a audit skládá aplikace. |
| [desired_state/legacy_v1.py](desired_state/legacy_v1.py) | `parse_legacy` a `parse_legacy_selector` zachovávají strukturu původního vstupu. Význam historických opkódů určuje samostatný verzovaný převod v aplikaci. |

Viz [Desired-State kontrakt a příklady](desired_state.md). Pro vývoj a CI jsou
v repozitáři také [tests/](tests/) a
[`.github/scripts/apply_repo_changes.py`](.github/scripts/apply_repo_changes.py).
Tyto cesty mají podpůrnou roli a aplikace z nich nic neimportují.

## Referenční příručky

- [Vstup, formátování a překlady](docs/input-format.md)
- [Soubory, disky, swap a zálohy](docs/storage.md)
- [Host, systemd, UART a Git](docs/host-integrations.md)
- [Unix účty, SSH a Samba](docs/accounts-ssh.md)
- [SFTP a SambaVault](docs/sftp.md)

## Pravidla pro Python a změny kontraktů

- Před přidáním funkce podle mapy najdi vlastníka, přečti jeho signaturu,
  bližší `AGENTS.md` a jedno existující použití nebo test.
- Nové a měněné rozhraní typuj včetně všech parametrů, návratů, callbacků
  a dat předávaných mezi vrstvami. Použij cílovou syntaxi podporovanou
  Pythonem 3.10. Pro strukturovaná data využij existující dataclasses, enumy,
  protokoly nebo `TypedDict` podle kontraktu. `None`, prázdný výsledek
  a chyba mají odlišený význam.
- Dokumentuj nutné podmínky, vedlejší účinky, výjimky, idempotenci a rozsah
  rollbacku. Historické rozhraní může mít částečné anotace nebo odlišný
  chybový kontrakt. Při úpravě zachovej kompatibilitu jeho volajících.
- Při změně kontraktu uprav dokumentaci vlastníka a tuto mapu, ověř knihovní
  test a skutečnou cestu v aplikaci. Obecná funkce patří do JBLibs, provozní
  rozhodnutí, konfigurace hostu a potvrzení operací do spotřebitele.
