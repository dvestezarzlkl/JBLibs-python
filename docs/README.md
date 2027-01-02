# Referenční dokumentace JBLibs

[Mapa modulů](../MODULES.md) je rozcestník podle názvu souboru a
odpovědnosti. Tato stránka vede od konkrétní potřeby k návodu,
formátu vstupu nebo chování při chybě.

## Rozhodovací mapa

```mermaid
flowchart TD
    Start{"Co potřebuji v aplikaci?"}
    Start --> UI["Terminál a uživatelská interakce"]
    Start --> Files["Soubory, disky a úložiště"]
    Start --> Host["Host, služby a integrace"]
    Start --> Access["Uživatelé a síťový přístup"]
    Start --> Plan["Konfigurace a plán změn"]

    UI --> Menu["Obrazovka a podmenu: c_menu"]
    UI --> Choice["Volba, F3, stránky a formuláře: input"]
    UI --> Render["Klávesy, barvy a tabulky: term, table, format"]

    Files --> Select["Výběr cesty: fs_helper a input"]
    Files --> Managed["Jeden atomický zápis: managed_fs"]
    Files --> Backup["Archiv adresáře: archive_backup"]
    Files --> Device["Blokové zařízení: fs_utils, fs_smart_bkp, disk_shrink"]
    Files --> Swap["Swap a využití paměti: fs_swap, fs_swap_nfo"]
    Files --> Logs["Audit a rotace logů bez restartu: logrotate"]

    Host --> Service["Služba nebo timer: systemdService"]
    Host --> UART["Sériový port a test: uart_tester"]
    Host --> Integrate["Identita hostu, Git nebo pošta: machine_info, git, mail"]

    Access --> Account["Unix účet a skupiny: systemUserManager"]
    Access --> Secure["SSH audit, klíče a politika: ssh_security, ssh_authorized_keys, sshd_config"]
    Access --> Sftp["Chroot a mounty: sftp"]
    Access --> Samba["Lokální Samba účet: samba_passdb"]

    Plan --> Bootstrap["Logger, INI a jazyky: helper a lng"]
    Plan --> State["Typovaný plán: desired_state"]
```

| Platforma | Rozsah |
|---|---|
| Ubuntu a nativní Windows | Terminálové menu, výběry, klávesy, tabulky a formátovací vrstva. Aplikace používá stejné API; konzolové backendy se volí v `term`. |
| Linux s odpovídajícími nástroji a právy | Správa účtů a skupin, SSHD, systemd, SFTP/CIFS, disky, swap a POSIX souborové operace. Podmínky jsou v příručce příslušného modulu. |
| Podle závislostí a runtime | UART vyžaduje sériový ovladač a dostupný Python balík pro sériovou komunikaci. Archiv adresáře vyžaduje `7z`. Git, pošta a síťové sondy mají podmínky vlastního rozhraní. |

| Když potřebuji | Kde začít |
|---|---|
| Sestavit terminálovou aplikaci, její hlavičku, položky a podmenu | [c_menu](../c_menu.md) |
| Vybrat jednu nebo více položek, vyplnit formulář nebo spustit příkazovou konzoli | [Vstup, formátování a překlady](input-format.md) |
| Číst klávesy a použít stejné menu na Ubuntu a Windows | [Terminál a konzolové backendy](../term.md) |
| Uspořádat sloupce, šířky a barvy či předat jeden řádek menu | [Tabulky](../table.md) |
| Udržet záhlaví a akce při F3, F5 a stránkování | [Stránkovaná tabulka a `still`](../table.md#stránkovaná-tabulka) |
| Určit, ve kterých údajích F3 hledá | [Rozsah řádku](../c_menu.md#rozsah-f3) a [sloupce tabulky](../table.md#sloupce-pro-f3) |
| Načíst jazyk, konfiguraci a logger aplikace, validovat typ nebo převést starší konfigurační formát | [Helper](../helper.md), [JBJH](../jbjh.md), [Configurator](../configurator.md), [JBEncode](../JBEncode.md) |
| Pracovat se soubory, získat diskovou inventuru, udělat zálohu nebo pracovat se swapem | [Soubory, disky, swap a zálohy](storage.md), [prohlížeč souborů](../Readme_fs_helper.md) |
| Zjistit identitu hostu, spravovat službu a timer, pracovat s UART nebo Gitem | [Host, systemd, UART a Git](host-integrations.md), [systemd API](../systemdService.md) |
| Sestavit a odeslat e-mail nebo přidat přílohu | [Pošta](../mail.md) |
| Spravovat Unix účty, skupiny, veřejné klíče, autentizační politiku a login audit | [Unix účty, SSH a Samba](accounts-ssh.md), [potvrzení z nové SSH relace](../session_ack.md), [lokální Samba passdb](../samba_passdb.md) |
| Vyhodnotit nebo nasadit SFTP účet, mountpoint, šablonu a SambaVault | [SFTP a SambaVault](sftp.md) |
| Popsat požadovaný stav hostu a sestavit typovaný plán | [Desired-State](../desired_state.md) |

## Použití v projektu

Pro audit, dry-run a instalaci pravidel rotace logů je vstupem
[logrotate](../logrotate.md); aplikace vybírá logy a potvrzuje dopad.

1. V [mapě modulů](../MODULES.md) dohledat vlastněný vstup a jeho
   referenční stránku. Při integraci zkontrolovat skutečnou signaturu
   v importované verzi a příklad existujícího spotřebitele nebo test.
2. Zvolit správný kontrakt. U interaktivních vstupů rozlišit zrušení,
   prázdný nebo nezměněný výsledek a chybu. U systémových operací
   ověřit, zda metoda pouze čte, nebo potřeba zahrnuje zápis,
   oprávnění, následné ověření či návrat.
3. Použít Python 3.10 nebo novější, připojit lib jako připnutý submodul
   a nastavit [logování aplikace](../Readme.md#povinná-konfigurace-hostitelské-aplikace).
   V novém typu menu vycházet z jednoho společného potomka a sdílených
   funkcí pro volby, tabulky, barvy a překlady.
4. Spustit odpovídající knihovní test a ověřit běžný vstup
   ve spotřebiteli. U přenositelné konzole pokrýt Ubuntu i nativní
   Windows. U serverové operace ověřit výsledek na schváleném
   linuxovém prostředí pro daný nástroj.

## Údržba dokumentace

Změna veřejného rozhraní nebo chování patří do stejného kroku jako
změna jeho vlastní referenční stránky. Při změně signatury, návratových
stavů, zrušení, vedlejšího účinku nebo platformy aktualizuj i příklady,
které se na daný kontrakt odkazují. Rozcestník a modulová mapa potřebují
úpravu, když se změní vhodná cesta nebo vlastník schopnosti.

Před přijetím změny porovnej dokumentovaný kontrakt s aktuálním zdrojem
a ověř platnost odkazů a příkladů. Interakční příklady musejí odpovídat
skutečnému terminálu a běžné cestě spotřebitele. Dohody o hranici
mezi knihovnou a aplikací dále drží [AGENTS.md](../AGENTS.md).
