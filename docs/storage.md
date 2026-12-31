# Soubory, disky, swap a zálohy

Tato příručka navazuje na [mapu modulů](../MODULES.md). Operace nad linuxovými
disky, mounty, fstab a swapem vyžadují odpovídající systémové nástroje
a oprávnění. Aplikace rozhoduje, co smí změnit, ověřuje identitu cíle
a uživatelské potvrzení. Knihovna poskytuje jednotlivé operace a jejich
výsledky.

| Potřeba | Vstup |
|---|---|
| Vybrat soubor nebo adresář v menu | [input.selectFile a selectDir](input-format.md), podrobnosti v [příručce fs_helper](../Readme_fs_helper.md) |
| Atomicky zapsat jeden spravovaný soubor a případně obnovit jeho původní stav | [managed_fs](../managed_fs.py) |
| Vytvořit souborový archiv adresáře | [archive_backup](../archive_backup.py) |
| Zjistit disky, oddíly, mounty a typ filesystému | [fs_utils](../fs_utils.py) |
| Zálohovat nebo obnovit obraz disku | [fs_smart_bkp](../fs_smart_bkp.py) |
| Ověřit a změnit velikost ext4 oddílu | [disk_shrink](../disk_shrink.py) |
| Zjistit, vytvořit nebo změnit swap | [fs_swap](../fs_swap.py), pro statistiku procesů [fs_swap_nfo](../fs_swap_nfo.py) |

## Jednotlivé soubory a adresáře

[fs_helper](../fs_helper.py) poskytuje `getDir()`, záznam `c_fs_itm` a prohlížeč
`fs_menu`. Režim `e_fs_menu_select` určuje typ výběru. Volající může filtrovat
položky, povolit skryté soubory a omezit navigaci na kořen. Pokud potřebuje jen
cestu, stačí vrstva `input.selectFile()` nebo `input.selectDir()`. Callbacky,
stránkování a metadatové položky popisuje [samostatný návod](../Readme_fs_helper.md).

[managed_fs](../managed_fs.py) pracuje s jedním koncovým prvkem absolutní
cesty. Rodiče musí existovat a žádný komponent cesty nesmí být symbolický
odkaz. Kořen souborového systému, speciální soubory a odkazy jako koncový
prvek jsou mimo tento kontrakt.

- `snapshot_managed_path(path, max_file_bytes=...)` vrací `ManagedPathSnapshot`
  druhu `missing`, `directory` nebo `file`. Soubor obsahuje bajty, velikost
  a SHA-256, u existujících prvků jsou dostupná práva a vlastník. Výchozí
  limit souboru je 8 MiB. Obsah snapshotu může obsahovat citlivou konfiguraci
  a patří do lokálního provedení operace.
- `ensure_managed_file(path, data, mode=..., uid=..., gid=...)`
  porovná obsah a metadata. Změnu zapíše přes dočasný soubor v cílovém
  adresáři, provede synchronizaci a atomickou náhradu. `True` označuje změnu,
  `False` už vyhovující stav.
- `ensure_managed_directory(path, mode=..., uid=..., gid=...)` vytvoří
  koncový adresář nebo srovná jeho zadaná metadata. Vrací stejný příznak změny.
- `restore_managed_path(snapshot)` obnoví uložený obsah a metadata souboru
  nebo metadata adresáře. U původně chybějícího prvku odstraní jeden
  soubor či prázdný adresář. Obsah neprázdného adresáře zůstane chráněný.
- Chybu operace rozlišuje `ManagedFsError`. Chybné typy parametrů mohou
  vyvolat `TypeError`. Souběžnost mezi více soubory, ověření výsledku a
  pořadí při obnově řeší volající na úrovni své operace.

Příklad pracuje jen s dočasnou cestou. V aplikaci naváže na zápis kontrola
konfigurace konkrétní služby.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from libs.JBLibs.managed_fs import (
    ensure_managed_file,
    restore_managed_path,
    snapshot_managed_path,
)

with TemporaryDirectory() as work:
    config = Path(work).resolve() / "service.conf"
    before = snapshot_managed_path(config)
    assert ensure_managed_file(config, b"enabled=true\n", mode=0o600)
    assert not ensure_managed_file(config, b"enabled=true\n", mode=0o600)
    restore_managed_path(before)
    assert not config.exists()
```

## Soubory a adresáře v archivu

Pro přehled archivů použijte `list_directory_backups(directory)`. Vynechá
odkazy a skryté rozpracované archivy. `verify_archive(path, password=...)`
kontroluje celý archiv. Volitelný argument `password` při vytváření zálohy
zapne i šifrování názvů a ověření před publikací. Heslo se předává přes
standardní vstup. Nedávejte ho do argumentů programu ani do logů.

Pro jediný zašifrovaný soubor použijte
`read_encrypted_member(path, "snapshot/manifest.json", password=pw, max_bytes=limit)`.
Vrací bajty do paměti, z archivu nevytváří soubory na disku. Volající odpovídá
za důvěryhodné lokální úložiště, vazbu na instanci, validaci obsahu a obnovu.

`archive_backup.create_directory_backup()` vyžaduje `7z` a existující
zdrojový adresář. Cíl musí být mimo zdroj, aby se archiv nezahrnul sám do sebe.
Zdrojový adresář je kořenovou položkou archivu. Výstup má časové označení
a při kolizi se použije volný název. Částečný archiv se zapisuje pod
dočasným názvem. Finální soubor vznikne po úspěšném běhu archivátoru.

Výsledek `DirectoryBackupResult` obsahuje `path` a `size_bytes`. Režim
cílového adresáře a výsledného souboru, volitelného vlastníka a čas
určují pojmenované parametry. Nevhodné umístění signalizuje `ValueError`,
nedostupný nebo neúspěšný archivátor `RuntimeError`. Chyby souborového
systému mohou navíc přijít z operačního systému.

`get_backup_stats()` čte archivy podle přípony a volitelně rekurzivně.
Vrací `BackupStats(count, size_bytes)`. Chybějící nebo nečitelný kořen
dává prázdný souhrn, takže tuto funkci používej pro statistiku a nikoli
pro ověření dostupnosti úložiště.

## Inventura zařízení a loop obrazy

`fs_utils.lsblk_list_disks()` vrací slovník `název → lsblkDiskInfo`.
Výchozí volba vynechá systémové disky. Dotaz lze omezit podle mountů a názvu
zařízení. `lsblkDiskInfo` rozlišuje samotný disk a potomky, `isSystemDisk`
zohledňuje i systémový oddíl pod zařízením. K procházení slouží
`haveMountPoints`, `haveAnyMountPoints` a `haveChildren`. Podpora staršího
výstupu `lsblk` patří tomuto modulu, který normalizuje `MOUNTPOINT` a podle
možností doplňuje identifikátor disku.

- `normalizeDiskPath()` sjednocuje zápis názvu a cesty zařízení.
  `getDiskPathInfo()` čte disk, `getDiskByPartition()` dohledává jeho
  rodiče a `getPartitionInfo()` vrací `partitionInfo`.
  `getDiskyByName()` je existující název vyhledávacího helperu.
- `partitionInfo.getExtendedInfo()` doplní údaje o filesystému.
  `detectFsType()`, `getExtSize()`, `getXfsSize()`, `getFsInfo()`
  a `getLabel()` slouží k dotazům. `fsInfo_ret` je strukturovaný výsledek
  zjištění velikosti. Hodnota `None` vyjadřuje nedostupný údaj.
- `getLoopImgInfo()` mapuje připojené obrazy, `chkImgFlUsed()` vrací
  `chkImgFlUsed_ret` pro konkrétní soubor a `chkMountpointUsed()` zjišťuje
  obsazenost cíle. `mountImageAsLoopDevice()` mění stav, může vyžadovat
  callback pro volbu mountpointu a při selhání hlásí `lsblkError`.
- `setPartitionLabel()` a metoda `partitionInfo.setLabel()` mění označení
  existujícího oddílu. `checkExt4()` spouští kontrolu ext4 a vrací
  `None` při úspěchu nebo chybový text. Použití nad aktivním filesystémem
  podléhá omezením kontrolního nástroje.

## Obrazy disku a ext4

[fs_smart_bkp](../fs_smart_bkp.py) pracuje s blokovými zařízeními.
`raw_backup()` vytvoří jediný obraz disku a manifest.
`smart_backup()` uloží layout a obrazy jednotlivých oddílů.
`restore_disk()` je obnova ze strukturované zálohy a přepisuje cílový disk.
Návratové hodnoty používají `onSelReturn`; údaje z manifestu a integritu
souborů kontrolují `c_bkp` a `c_bkp_hlp`. Volající před obnovou
ověřuje velikost, správné zařízení, aktivní mounty, identitu zálohy
a souhlas k přepsání. Příznak `confirmQuery` ovlivňuje dialog obnovy.
Ověření SHA-256 souboru dokládá integritu obrazu vůči manifestu.

[disk_shrink](../disk_shrink.py) používá nástroje pro ext filesystem
a tabulku oddílů. `get_block_size()` je dotaz, jeho výsledek je v bajtech
nebo `None`. `e2fsck()` spouští kontrolu ext4 a vrací `onSelReturn`.
`shrink_disk()` mění velikost etapy zmenšení a u úspěchu předává
zjištěnou cílovou velikost v bajtech přes `data`. Případná zadaná
`spaceSize` je v GiB. `post_shrink_partition_align()` umí ověřit plán
s `dryRun` a hlásí `None` při úspěchu nebo chybový text.
`extend_disk_part_max()` rozšiřuje související oddíl a souborový systém.
Každý krok předpokládá správně vybraný ext4 oddíl ve stavu předepsaném
nástroji a samostatně ověřenou zálohu.

## Swap a paměť

`fs_swap.getListOfActiveSwaps()` vrací `swap_info` s typem, cestou,
velikostí, využitím a prioritou. Výchozí výběr se týká souborových
swapů. `swapIsActive(filename)` ověřuje konkrétní swap soubor.
`getCurMemInfo()` vrací `curMemInfo` s údaji o dostupné paměti
a swapu. Velikosti používají objekty `bytesTx`, poměry čti přes
`mem_usage_percent` a `swap_usage_percent`.

`swap_mng` sdružuje `create_swap_img()`, `modifySizeSwapFile()`
a `remove_swap_img()`. Jde o změny souboru a systémového stavu swapu.
`modifyFstabSwapEntry()` vlastní trvalý zápis swapové položky ve fstab.
Při změně velikosti a odstranění má spotřebitel vyhodnotit dostupnou
paměť a potvrdit zásah, protože vypnutí swapu může vyžadovat uvolnění RAM.

`fs_swap_nfo.collect_processes(minswap=...)` čte `/proc` a vrací
`SwapProcess` s PID, uživatelem, využitím paměti a údaji o příkazu.
Minimální `VmSwap` je v jednotkách kB podle `/proc`. Při práci s daty
použij kolekci přímo. Pro výstup jsou připravené `print_table()`
a `print_json()`; omezení sloupce příkazu u tabulky patří zobrazení.
