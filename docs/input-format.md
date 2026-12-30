# Vstup, formátování a překlady

Terminálové aplikace skládají obrazovku pomocí [c_menu](../c_menu.md).
[term.py](../term.md) vlastní klávesy, práci s obrazovkou, barvy a okamžitou
odezvu po výběru. [table.py](../table.md) vlastní řádky více sloupců.
Tato příručka navazuje na jejich kontrakty formulářů a výběrových dialogů.

## Výběr a potvrzení

| Potřeba | API a výsledek |
|---|---|
| Vybrat jednu hodnotu | `input.select()` a `select_item(label, choice, data)`. Vrací `selectReturn` s `item` a `calcWidth`. Zrušení dává `item is None`. Čti `item.data`, pokud obsluha pracuje s objektem, a `item.choice`, pokud potřebuje klávesovou volbu. |
| Dlouhý seznam | `select(..., itemsOnPage=N)` nabízí PgUp/PgDn, Home/End a [fulltext F3](../c_menu.md#výběr-stránkování-filtr-a-checkboxy) nad celým formátovaným řádkem. Původní volba a datová hodnota zůstávají spojené se stejnou položkou. Informační řádek bez volby se nemůže vrátit jako vybraná položka. |
| Záhlaví tabulky, sekce a akce na každé stránce | Označ jejich položky `still=True`. Místo určuje pořadí v seznamu. [Příklad s F3 a F5](../table.md#stránkovaná-tabulka). |
| Omezit F3 na popisek či konkrétní sloupce | [`filterScope=FilterScope.BODY`](../c_menu.md#rozsah-f3) vynechá pravou hodnotu. [`search_columns`](../table.md#sloupce-pro-f3) určí prohledávané buňky pro oba rozsahy. |
| Více zaškrtnutých možností | `select_check()` pracuje s unikátními řetězci v `select_item.data`. Potvrzení vrací `SelectCheckResult(selected, saved=True)`. Esc vrací `None`. Clear upraví výběr v otevřeném dialogu. Volitelná správa vrátí `saved=False`; volající může otevřít správu, bez uložení výběru. |
| Potvrdit rozhodnutí | `confirm()` vrátí `True` po přijetí potvrzovací volby, jinak `False`. Podporuje sdílené `processingText`. |
| Počkat po výpisu | `anyKey()` podle parametru čeká na klávesu nebo Enter. |

Objekt `selectReturn` patří návratu z výběru. `c_menu.onSelReturn`
patří callbacku aplikace a řídí její zprávu, data a ukončení menu.
U výsledku výběru můžeš mít vybranou položku i s `data=None`. Zrušení
poznáš podle `item`, nikoli podle hodnoty dat.

Při dlouhých seznamech používej stránkovaný selektor pro jednu volbu.
Od JBLibs 1.3.1 lze do běžného i stránkovaného `select()` předat
`refreshItems` jako callback bez argumentů, který při F5 vrátí nový
seznam. Při recyklaci se zachová filtr a stránka se případně omezí
na platný rozsah. Běžný pohyb ani změna filtru callback nespouštějí.
V odvozeném `c_menu` použij pro stejný výslovný refresh `onRefresh`.
Položky hlavního aplikačního menu a podmenu zachovávají vlastní lifecycle
popsaný v [referenci c_menu](../c_menu.md). Zobrazený text a data mají
nezávislé role. Výběr neodvozuj zpětně ze seřazených nebo zkrácených
řádků rendereru.

```python
from libs.JBLibs.input import select, select_item

def select_profile(profiles: tuple[str, ...]) -> str | None:
    result = select(
        "Vyberte profil",
        [select_item(label=profile, data=profile) for profile in profiles],
        itemsOnPage=12,
        processingText="",
    )
    if result.item is None:
        return None
    return str(result.item.data)
```

Doplněný popisek pro `processingText` se zobrazí po přijetí platné
volby před předáním práce aplikaci. Prázdný řetězec odezvu výslovně
vypne, například v rychlém výběru otevřeném jako krok většího
formuláře. Pro tajné hodnoty se zobrazení přijaté hodnoty nepoužívá.

## Formuláře

`get_input(action, ...)` vrací řetězec a při `q` vrací `None`.
`titleNote` vloží stručnou nápovědu, `rgx` může být regulární výraz
nebo validační callback. Prázdná hodnota se přijímá s `accept_empty=True`
a liší se od zrušení. `get_username()` sestaví nápovědu a používá
tento mechanismus pro uživatelská jména.

- `validate_port()` v běžném režimu připouští 1024 až 65535.
  `full=True` umožní 1 až 65535. `get_port()` přes svou historickou
  anotaci vrací text z `get_input()` nebo `None`. Po kontrole zrušení
  jej aplikace může převést na `int`.
- `get_pwd()` a `get_pwd_confirm()` čtou bez běžného echa a při
  zrušení vracejí `None`. `hash_password()` je existující bcrypt
  helper, pokud jej konkrétní spotřebitel požaduje. Návrat hesla slouží
  k dané operaci, ne k zobrazení nebo zaznamenání.
- `normalize_ip_cidr()` normalizuje adresu i rozsah IPv4/IPv6 a
  neplatný vstup signalizuje `ValueError`. `edit_ip_cidr_list()`
  vlastní dočasný editor a vrátí normalizovanou n-tici nebo `None`
  při zrušení. Uložení a následné použití vlastní aplikace.
- `inputCliSize()` vrací `cliSize` v zadaných mezích nebo `None`.
  Meze, zobrazení a převod používej podle jednotky konkrétní operace.
- `selectFile()` a `selectDir()` vracejí absolutní `Path` nebo
  `None`. Volby `hidden`, `filterList` a `lockToDir` ovlivňují
  procházení. Callbacky pro zobrazení a výběr popisuje
  [příručka prohlížeče souborů](../Readme_fs_helper.md).
- `setMinMessageWidth()` a `getMinMessageWidth()` nastavují a čtou
  sdílenou výchozí šířku vstupních funkcí. Při izolovaném dialogu
  upřednostni šířku parametrem konkrétního volání.

## Textová příkazová konzole

`input.terminal()` lze použít místo ruční vyhodnocovací smyčky pro CLI režim.
`header` a `footer` mohou být statické nebo vypočtené z
`terminal_context`. Titul je statický.
`terminal_command` rozšiřuje callback o metadata nápovědy.
Registrovaný příkaz po prefixu, výchozí `:`, předá callbacku kontext
a zbytek řádku, vykreslí výsledek a pokračuje. Běžný řádek se vrátí
volajícímu. Výchozí volba odchodu `q` nebo EOF vrací `None`.

Historie je oddělená pomocí `historyKey`, případně míří do určeného
`historyFile`. Po ukončení konzole se obnoví předchozí kontext readline.
Konzole je vhodná pro netajné příkazy a hodnoty, například pro
[UART](host-integrations.md#uart-tester).

## Formátování hodnot

[format.py](../format.py) vlastní čas, velikosti a formátování pro
uživatelské výstupy. Volící kód si drží jednotky explicitně.

| Datový typ | Použití |
|---|---|
| `strTime` a `strTimeUSec` | Trvání v mikrosekundách, případně složený text `"1m 30s"`. Pro numerické hodnoty čti `getUSec()`, `getMSec()` nebo `getSec()`. `decode()` použij pro převod přijímaného textu. |
| `bytesTx` | Textová reprezentace velikosti, včetně formátování a dekódování textu s jednotkou. Číselná hodnota je dostupná přes `bytes`. |
| `bytesVal` | Reprezentace pro práci s celým počtem bajtů a převod na `int`, doplněná formátováním. |
| `cliSize` | Hodnota velikosti pro CLI s celočíselnou hodnotou a suffixem, například `512M`, `1GB` nebo `1GiB`. Pro tyto binární velikosti je základ 1024. Režim `ifIntIsMiB` určuje význam celočíselného vstupu a výstupu `value`. Pro jednoznačný počet bajtů použij vždy `inBytes`. |
| `dateTimeFormat` | `mysql()`, `filename()`, `CZ()` pro výstup s `d` pro datum, `t` pro čas a `dt` pro obojí. Volající odpovídá za správnou časovou zónu vstupu. |
| `currencyTx` | Formát a převod částky s volitelnou měnou, oddělovači, přesností a pozicí měnového symbolu. Výchozí je CZK. |

```python
from libs.JBLibs.format import cliSize, strTime

assert cliSize("512M").inBytes == 512 * 1024 ** 2
assert strTime("1m 30s").getSec() == 90
```

Pro více sloupců použij [TableField a renderer](../table.md). Do
`c_menu_item.data` předávej původní hodnoty. Barvu u sloupce odvoď
z nezformátované hodnoty v `on_done` a použij `term.text_color()`
s `en_color`. Zkratku pro skrácený popisek nepoužívej jako identitu
vybraného objektu.

## Jazyk a platformy

`helper.setLng()` volí jazyk aplikace. Modul s UI texty nejdřív
naimportuje svůj `lng/default.py` a zavolá `loadLng()`, který
z dostupných překladů doplní příslušnou sadu klíčů. Knihovna má
[`lng/`](../lng/) a balík SFTP vlastní [`sftp/lng/`](../sftp/lng/).
Jazyk mění zobrazené texty. Význam hodnoty, identifikátory a shortcut
navazují na vlastní systémový nebo aplikační kontrakt.
Příklad a varianty načtení popisuje [helper.md](../helper.md).

`term.getKey()`, klávesové mapy `TerminalKey` a `c_menu.keyBind`
zajišťují společný kontrakt. `term_windows.decode_key()` a
`WindowsConsole` tvoří backend pro Windows, nikoli druhé aplikační API.
Backend čte přes `msvcrt`, mapuje rozšířené klávesy a připravuje režim
výstupu. Ubuntu používá svou větev termios a PTY. Kód aplikace
pracuje s abstrakcí kláves a stav obrazovky nespravuje vlastními
sekvencemi. Odkazy k volbám a minimálním závislostem jsou v
[term.md](../term.md) a v [instalačních poznámkách](../Readme.md).
