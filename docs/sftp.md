# SFTP a SambaVault

SFTP v JBLibs pokrývá lokální chroot účty, veřejné klíče, bind mounty
a službu SambaVault. Spotřebitel vlastní menu, editaci požadované
konfigurace, potvrzení, širší zálohu a audit. Rozhodnutí a invarianta
pro vývoj jsou v [pravidlech balíku](../sftp/AGENTS.md).

| Oblast | Vlastník |
|---|---|
| Konstanty a základní jail adresář | [sftp.glob](../sftp/glob.py) |
| Požadovaná konfigurace, validace, Apply a export | [sftp.parser](../sftp/parser.py) |
| Rozlišení lokálních mountů a šablon | [sftp.mountpoint_templates](../sftp/mountpoint_templates.py) |
| Jeden mountpoint a skupiny | [sftp.mountPoint](../sftp/mountPoint.py), [sftp.mounts](../sftp/mounts.py) |
| Samba sdílení a CIFS dostupnost | [sftp.sambaPoint](../sftp/sambaPoint.py) |
| Chroot uživatel a jeho klíče | [sftp.user](../sftp/user.py), [sftp.userCerts](../sftp/userCerts.py) |
| Efektivní SSH konfigurace | [sftp.ssh](../sftp/ssh.py) a společná [správa sshd](accounts-ssh.md#spravovaný-sshd-a-potvrzení-změny) |

## Návrh a validace

`parser.check_config_exists()` zjišťuje použitelnou konfigurační cestu.
`getDefaultEtcConfigPath()` řeší výchozí umístění a `safeName()` omezuje
názvy v místech, kde se používají v cestách či systémových názvech.
`check_config_valid(cfg)` vrací `(True, None)` nebo
`(False, chybová_zpráva)`. Ověřuje uživatele, názvy, zdrojové cesty,
alespoň jeden účinný mount a předané klíče. Volitelné `adminMail`
a uživatelské `mail` se validují pouze při přítomnosti.
Uživatelské chyby používají lokální katalog `sftp/lng`.

`mountpoint_templates.resolve_mountpoint_records(config, user_data)`
je výpočet nad daty a vrací `(records, errors)`. Pro editaci obsahuje
i vypnuté záznamy. `MountpointRecord` drží stabilní identitu, label,
zdrojovou cestu, povolení, zápis, převzetí vlastnictví a informaci o
zdroji či šabloně. Lokální mounty zachovávají historické výchozí volby
povoleno, RW a vlastnictví uživatele. U šablon se záznam musí výslovně
povolit, bez další volby je read-only a nepřebírá vlastnictví.
`effective_mountpoint_records(records)` vybírá účinné záznamy.
Před použitím výsledku vyhodnoť celé pole chyb, například kolizi názvů.

Příklad výpočtu pouze nad konfigurací.

```python
from libs.JBLibs.sftp.mountpoint_templates import (
    effective_mountpoint_records,
    resolve_mountpoint_records,
)

user = {
    "sftpuser": "example",
    "sftpmounts": {"reports": "/srv/reports"},
    "pointsSet": {"reports": {"enabled": True, "rw": False, "my": False}},
}
records, errors = resolve_mountpoint_records({"users": [user]}, user)
assert not errors
assert [record.label for record in effective_mountpoint_records(records)] == ["reports"]
assert not records[0].rw
```

Skutečnou existenci zdroje, použitelný SSH klíč a hostitelské
předpoklady zkontroluje před aplikací validace a systémová vrstva.

## Aplikace, čtení a odstranění

`parser.createUserFromJson(cfg=..., errors_out=...)` je Apply.
Bere konfiguraci v paměti nebo čte výchozí konfiguraci hostu.
Vytváří či synchronizuje účty a mountpointy. Vrací seznam
`sftpUserMng` nebo `None`; volitelný seznam `errors_out` sbírá
konkrétní chyby. Změny nelze odvodit jen z názvu funkce nebo z počtu
vrácených účtů. Po Apply ověř účty, cíle a dostupnost mountů podle
požadovaného stavu.

`listActiveUsers()` poskytuje inventuru. `createJson(overwrite=...)`
sestavuje konfiguraci z aktivního stavu a zachovává uživatelská mailová
metadata podle existující konfigurace. Jde o výstup na disk. Samostatné
`uninstallUser()`, `uninstallUnwantedUsers()` a `uninstallAllUsers()`
odebírají účty a související stav. Volající ověřuje přesný rozsah,
stav mountů a potřebné potvrzení.

- `sftpUserMng` zprostředkuje existenci účtu, `getUserHome()`,
  `create_user()` a `delete_user()`. Pro SSH používá skutečný home.
- `userCertsManager` obsluhuje existující lokální evidenci klíčů
  a příslušný veřejný materiál. `sftp.ssh` poskytuje `ensureSSHDir()`,
  `ensureJail()`, `ensure_ssh_key()`, odebrání odpovídajícího klíče
  a spravovanou konfiguraci sshd přes společný backend.
- `validate_sftp_effective()` ověřuje konkrétního uživatele, chroot
  a očekávaný zdroj autorizovaného klíče. `validate_sshd_config()`
  kontroluje konfiguraci a `restart_sshd()` ověřuje před restartem
  službu se skutečným systémovým názvem.
- `sftpUserMountpoint` modeluje zdroj, cíl, oprávnění a typ připojení.
  `mountpointsManager` řeší seznam, hledání, nastavení, odstranění a
  skupiny svázané s mounty. `write_fstab()`, `remove_fstab()` a
  `can_umount()` se používají v odpovídajícím SFTP workflow.
  Obecnou správu Unix skupin vlastní [systemUserManager](accounts-ssh.md).

Před odebráním jail adresáře je podstatný údaj z mountinfo o jailu
i všech podcestách. Při neověřeném nebo aktivním mountu má jail zůstat
zachovaný.

## SambaVault a dostupnost CIFS

`sambaPoint.smbHelp` spravuje lokální službu Samba, pojmenovaná
sdílení a jejich CIFS cíle. Dostupnost balíků zjišťují
`checkSambaInstalled()` a `checkCIFSInstalled()`. Servisní účet a
jeho Samba přístup spravuje právě tento modul. Přihlašovací údaje
vznikají při čisté inicializaci a uchovávají se v chráněném lokálním
souboru. Existující funkční servisní účet se při běžném startu
nepřepisuje. Chybějící soubor u již zavedeného účtu je stav k řešení.

Změny mountů se skládají v dávce `smbHelp.beginBatch()` /
`smbHelp.endBatch()`. Vnořené dávky čekají s finalizací na vnější
hranici. `ensureMountpoint()`, `removeSharePoint()` a fronty CIFS
používají sdílené operace pro fstab a Samba. Finalizace ověřuje
konfiguraci přes `testparm`, pracuje s dotčenými mounty, ověří
pozorovaný mount po připojení a má omezenou recovery cestu pro
selhání remountu. Cizí a nezměněné mounty se chrání potřebným
omezením rozsahu. Při připojení musí podkladový adresář vyhovět kontrole,
aby mount neskryl existující data.

Úspěch určuje přesná shoda množiny spravovaných dvojic
`(source, target)` z finálního fstab s pozorovanými živými CIFS mounty.

- `getConfiguredManagedCIFS()` a `getMountedManagedCIFS()` jsou
  obě pozorování potřebná k porovnání.
- `getManagedCIFSInvariant(...)` vrací dvojici `(missing, unexpected)`.
  Obě kolekce musí být prázdné.
- `assertManagedCIFSInvariant()` při neshodě hlásí
  `ManagedCIFSInvariantError`. `waitManagedCIFSInvariant()` čeká
  omezeně na dostupnost a neočekávaný mount posuzuje jako chybu.
- `reconcileAllManagedCIFS()` bezpečně obnoví chybějící spravované
  cíle a vrací ověřený počet. Neočekávané mounty vyžadují posouzení
  místo tichého nahrazení. Společný kontrakt se používá při Apply i po startu.

Pro běžnou Samba identitu používej
[rozhraní passdb](../samba_passdb.md). Čistý bind mount použije
SFTP mountovací workflow bez SambaVaultu.
